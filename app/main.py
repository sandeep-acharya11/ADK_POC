"""FastAPI front end for the supervisor.

Endpoints
    GET    /                        static chat UI
    GET    /healthz                 liveness probe (no LLM call)
    GET    /readyz                  readiness probe (checks config is present)
    POST   /api/chat                one orchestrated turn
    POST   /api/reset               drop a session's history

    GET    /api/registry/agents     who the supervisor can delegate to
    POST   /api/registry/agents     onboard an agent by its base URL
    DELETE /api/registry/agents/{n} remove an agent
    POST   /api/registry/refresh    re-fetch every agent card now

The registry endpoints are the onboarding surface. An agent calls POST itself
at startup (that is all `agentkit` does), and a human can call the same
endpoint with curl, with scripts/register_agent.ps1, or from the UI.
"""

from __future__ import annotations

import logging
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.chat_service import ChatService
from app.config import settings
from app.drift import (
    DriftConfigurationError,
    DriftEvaluationError,
    evaluate_agent,
)
from app.registry import RegistryError
from app.runtime import registry, start_registry, stop_registry

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
)
logger = logging.getLogger("adk-supervisor")

STATIC_DIR = Path(__file__).parent / "static"

chat_service: ChatService | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global chat_service
    if not settings.openai_api_key:
        # Fail loudly at startup rather than on the first user message.
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Set it in .env for local runs, or as a "
            "Container App secret in Azure."
        )
    logger.info(
        "Starting %s with model %s", settings.app_name, settings.openai_model
    )
    await start_registry()
    chat_service = ChatService(registry)
    try:
        yield
    finally:
        logger.info("Shutting down %s", settings.app_name)
        if chat_service is not None:
            await chat_service.aclose()
        await stop_registry()


app = FastAPI(
    title="ADK Supervisor",
    description=(
        "A supervisor agent built on Google ADK that plans a goal and "
        "delegates the steps to specialist agents discovered over A2A."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    session_id: str | None = None
    user_id: str = Field(default="web-user", max_length=128)


class PlanStep(BaseModel):
    step: int
    agent: str
    action: str


class Plan(BaseModel):
    goal: str = ""
    steps: list[PlanStep] = []


class TraceStepModel(BaseModel):
    name: str
    kind: str
    request: str = ""
    status: str = "pending"
    response: str = ""


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    tool_calls: list[str] = []
    plan: Plan | None = None
    trace: list[TraceStepModel] = []


class ResetRequest(BaseModel):
    session_id: str
    user_id: str = Field(default="web-user", max_length=128)


class RegisterRequest(BaseModel):
    base_url: str = Field(
        ...,
        min_length=1,
        max_length=2048,
        description=(
            "Where the agent is reachable, e.g. https://ca-weather.example.io "
            "or http://weather-agent:8080. Its A2A card is read from "
            "<base_url>/.well-known/agent-card.json."
        ),
    )
    card_path: str = Field(
        default="/.well-known/agent-card.json",
        max_length=512,
        description="Override only if the agent serves its card elsewhere.",
    )


# --------------------------------------------------------------------------
# Auth for registry writes
# --------------------------------------------------------------------------


def require_registry_token(
    x_registry_token: str | None = Header(default=None),
) -> None:
    """Guard the registry's write endpoints with a shared secret.

    Empty REGISTRY_TOKEN leaves the registry open, which is fine on a private
    network and wrong on a public one - an open registry lets anyone point the
    supervisor at an agent of their choosing.
    """
    expected = settings.registry_token
    if not expected:
        return
    if not x_registry_token or not secrets.compare_digest(
        x_registry_token, expected
    ):
        raise HTTPException(
            status_code=401,
            detail="A valid X-Registry-Token header is required.",
        )


def _service() -> ChatService:
    if chat_service is None:  # pragma: no cover - lifespan guarantees this
        raise HTTPException(status_code=503, detail="Service still starting up")
    return chat_service


# --------------------------------------------------------------------------
# Health
# --------------------------------------------------------------------------


@app.get("/healthz", include_in_schema=False)
async def healthz() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/readyz", include_in_schema=False)
async def readyz() -> JSONResponse:
    """Ready once the LLM is configured.

    Deliberately not gated on having agents registered: a supervisor with an
    empty roster is a working supervisor that says so, and gating here would
    deadlock a deployment where the agents register *after* the supervisor
    becomes reachable.
    """
    ready = chat_service is not None and bool(settings.openai_api_key)
    return JSONResponse(
        {
            "status": "ready" if ready else "not-ready",
            "model": settings.openai_model,
            "agents_registered": len(registry.all_agents()),
            "agents_live": len(registry.live_agents()),
        },
        status_code=200 if ready else 503,
    )


# --------------------------------------------------------------------------
# Chat
# --------------------------------------------------------------------------


@app.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    try:
        reply = await _service().send_message(
            user_id=request.user_id,
            session_id=request.session_id,
            message=request.message,
        )
    except Exception:
        logger.exception("Supervisor turn failed")
        raise HTTPException(status_code=502, detail="The supervisor failed to respond.")

    return ChatResponse(
        reply=reply.text,
        session_id=reply.session_id,
        tool_calls=reply.tool_calls,
        plan=Plan(**reply.plan) if reply.plan else None,
        trace=[TraceStepModel(**vars(step)) for step in reply.trace],
    )


@app.post("/api/chat/stream", include_in_schema=False)
async def chat_stream(request: ChatRequest) -> StreamingResponse:
    service = _service()

    async def events():
        try:
            async for event in service.stream_message(
                user_id=request.user_id,
                session_id=request.session_id,
                message=request.message,
            ):
                payload = json.dumps(event, ensure_ascii=True, separators=(",", ":"))
                yield f"event: {event['type']}\ndata: {payload}\n\n"
        except Exception:
            logger.exception("Supervisor streaming turn failed")
            payload = json.dumps(
                {"type": "error", "message": "The supervisor failed to respond."}
            )
            yield f"event: error\ndata: {payload}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/reset")
async def reset(request: ResetRequest) -> JSONResponse:
    try:
        await _service().reset_session(
            user_id=request.user_id, session_id=request.session_id
        )
    except Exception:
        logger.exception("Session reset failed")
        raise HTTPException(status_code=502, detail="Could not reset the session.")
    return JSONResponse({"status": "reset"})


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------


def _registry_payload() -> dict[str, Any]:
    agents = registry.all_agents()
    return {
        "version": registry.version,
        "count": len(agents),
        "live_count": sum(1 for a in agents if a.status == "live"),
        "agents": [a.to_dict() for a in agents],
    }


@app.get("/api/registry/agents")
async def list_agents() -> JSONResponse:
    return JSONResponse(_registry_payload())


@app.post(
    "/api/registry/agents",
    status_code=201,
    dependencies=[Depends(require_registry_token)],
)
async def register_agent(request: RegisterRequest) -> JSONResponse:
    """Onboard an agent, or refresh one that is already onboarded.

    Idempotent by design: this is also the heartbeat endpoint, so an agent
    calling it every 30 seconds costs one card fetch and nothing else.
    """
    try:
        entry = await registry.register(
            request.base_url, source="self-registration", card_path=request.card_path
        )
    except RegistryError as exc:
        # 400, not 500: the supervisor is fine, the submitted agent is not.
        raise HTTPException(status_code=400, detail=str(exc))

    return JSONResponse(
        {"status": "registered", "agent": entry.to_dict()}, status_code=201
    )


@app.delete(
    "/api/registry/agents/{tool_name}",
    dependencies=[Depends(require_registry_token)],
)
async def deregister_agent(tool_name: str) -> JSONResponse:
    if not await registry.deregister(tool_name):
        raise HTTPException(status_code=404, detail=f"No agent named {tool_name!r}.")
    return JSONResponse({"status": "deregistered", "tool_name": tool_name})


@app.post("/api/registry/refresh", dependencies=[Depends(require_registry_token)])
async def refresh_registry() -> JSONResponse:
    await registry.refresh()
    return JSONResponse(_registry_payload())


@app.post(
    "/api/registry/agents/{tool_name}/evaluate",
    dependencies=[Depends(require_registry_token)],
)
async def evaluate_registered_agent(tool_name: str) -> JSONResponse:
    agent = registry.get(tool_name)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"No agent named {tool_name!r}.")
    if agent.status != "live":
        raise HTTPException(
            status_code=409,
            detail="The agent must be live before it can be evaluated.",
        )
    try:
        evaluation = await evaluate_agent(agent)
    except DriftConfigurationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DriftEvaluationError as exc:
        logger.warning("Drift evaluation failed for %r: %s", tool_name, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if not await registry.record_drift_evaluation(tool_name, evaluation):
        raise HTTPException(status_code=404, detail=f"No agent named {tool_name!r}.")
    return JSONResponse({"tool_name": tool_name, "evaluation": evaluation})


# --------------------------------------------------------------------------
# Static UI
# --------------------------------------------------------------------------

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=settings.port,
        reload=bool(os.environ.get("DEV_RELOAD")),
    )
