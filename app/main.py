"""FastAPI front end for the ADK chat agent.

Endpoints
    GET  /                 static chat UI
    GET  /healthz          liveness probe (no LLM call)
    GET  /readyz           readiness probe (checks config is present)
    POST /api/chat         one conversational turn
    POST /api/reset        drop a session's history
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.chat_service import ChatService
from app.config import settings

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
)
logger = logging.getLogger("adk-chat")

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
    chat_service = ChatService()
    yield
    logger.info("Shutting down %s", settings.app_name)


app = FastAPI(
    title="ADK Chat",
    description="A sample chat agent built on Google ADK with an OpenAI model.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    session_id: str | None = None
    user_id: str = Field(default="web-user", max_length=128)


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    tool_calls: list[str] = []


class ResetRequest(BaseModel):
    session_id: str
    user_id: str = Field(default="web-user", max_length=128)


def _service() -> ChatService:
    if chat_service is None:  # pragma: no cover - lifespan guarantees this
        raise HTTPException(status_code=503, detail="Service still starting up")
    return chat_service


@app.get("/healthz", include_in_schema=False)
async def healthz() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/readyz", include_in_schema=False)
async def readyz() -> JSONResponse:
    ready = chat_service is not None and bool(settings.openai_api_key)
    return JSONResponse(
        {"status": "ready" if ready else "not-ready", "model": settings.openai_model},
        status_code=200 if ready else 503,
    )


@app.post("/api/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    try:
        reply = await _service().send_message(
            user_id=request.user_id,
            session_id=request.session_id,
            message=request.message,
        )
    except Exception:
        logger.exception("Agent turn failed")
        raise HTTPException(status_code=502, detail="The agent failed to respond.")

    return ChatResponse(
        reply=reply.text, session_id=reply.session_id, tool_calls=reply.tool_calls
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
