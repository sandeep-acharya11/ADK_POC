"""Serve an ADK agent as a containerised A2A service.

An agent author writes `agent.py` with a `root_agent`, and `agentkit` does the
rest: exposes it over A2A, publishes its agent card and configured drift
profile, adds health probes and announces it to the supervisor.

What `to_a2a` gives us is the A2A protocol surface itself - the JSON-RPC route
and `/.well-known/agent-card.json`, with the card built by reflecting over the
agent's name, description and tools. That card is the agent's whole contract:
the supervisor reads it to decide what this agent is for, so an agent's
`description` and its tool docstrings are the public API, not internal notes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from agentkit.config import AgentSettings, settings as default_settings
from agentkit.registration import register_once, registration_loop

logger = logging.getLogger("agentkit")


def build_model(settings: AgentSettings | None = None) -> LiteLlm:
    """The LiteLLM model every kit agent uses unless it overrides it.

    LiteLLM reads OPENAI_API_KEY and OPENAI_API_BASE from the process
    environment; they are set here from settings so configuration has one
    source.
    """
    cfg = settings or default_settings
    if cfg.openai_api_key:
        os.environ.setdefault("OPENAI_API_KEY", cfg.openai_api_key)
    if cfg.openai_api_base:
        os.environ.setdefault("OPENAI_API_BASE", cfg.openai_api_base)
    return LiteLlm(model=cfg.openai_model)


def build_app(agent: Agent, settings: AgentSettings | None = None) -> Starlette:
    """Wrap an ADK agent with A2A, health, profile and registration routes."""
    cfg = settings or default_settings
    protocol, host, port = cfg.card_url_parts()
    custom_card: object | None = None
    if cfg.agent_card:
        with Path(cfg.agent_card).open(encoding="utf-8") as card_file:
            custom_card = json.load(card_file)
    drift_evaluation: object | None = None
    if cfg.drift_evaluation_file:
        with Path(cfg.drift_evaluation_file).open(encoding="utf-8") as profile_file:
            drift_evaluation = json.load(profile_file)
        if not isinstance(drift_evaluation, dict):
            raise ValueError("The drift evaluation profile must contain a JSON object.")

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        task: asyncio.Task[None] | None = None
        if cfg.supervisor_url:
            if cfg.register_required:
                # Fail fast when the deployment says registration is mandatory,
                # so a misconfigured AGENT_PUBLIC_URL shows up as a failed
                # rollout instead of an agent nobody can find.
                await register_once(cfg)
                logger.info("Registered with supervisor at %s", cfg.supervisor_url)
            task = asyncio.create_task(
                registration_loop(cfg), name="agentkit-registration"
            )
        else:
            logger.info(
                "SUPERVISOR_URL is not set; serving without self-registration."
            )
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "agent": agent.name})

    async def readyz(_: Request) -> JSONResponse:
        ready = bool(cfg.openai_api_key)
        return JSONResponse(
            {
                "status": "ready" if ready else "not-ready",
                "agent": agent.name,
                "model": cfg.openai_model,
                "public_url": cfg.resolved_public_url(),
            },
            status_code=200 if ready else 503,
        )

    async def custom_agent_card(_: Request) -> JSONResponse:
        return JSONResponse(custom_card)

    async def drift_evaluation_profile(_: Request) -> JSONResponse:
        return JSONResponse(drift_evaluation)

    app = to_a2a(
        agent,
        host=host,
        port=port,
        protocol=protocol,
        lifespan=lifespan,
        agent_card=cfg.agent_card,
    )

    # to_a2a attaches its own routes during startup by extending app.routes,
    # so these are matched first and nothing shadows them.
    app.routes.insert(0, Route("/healthz", healthz, methods=["GET"]))
    app.routes.insert(1, Route("/readyz", readyz, methods=["GET"]))
    if custom_card is not None:
        app.routes.insert(
            2,
            Route(
                "/.well-known/agent-card.json",
                custom_agent_card,
                methods=["GET"],
            ),
        )
    if drift_evaluation is not None:
        app.routes.insert(
            2,
            Route(
                "/.well-known/drift-evaluation.json",
                drift_evaluation_profile,
                methods=["GET"],
            ),
        )
    return app


def serve(agent: Agent, settings: AgentSettings | None = None) -> None:
    """Build the app and run it. The entire body of a kit agent's main()."""
    import uvicorn

    cfg = settings or default_settings
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
    )

    if not cfg.openai_api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Set it in .env for local runs, or as a "
            "Container App secret in Azure."
        )

    logger.info(
        "Serving agent %r on %s:%s; A2A card at %s/.well-known/agent-card.json",
        agent.name,
        cfg.host,
        cfg.port,
        cfg.resolved_public_url(),
    )
    uvicorn.run(
        build_app(agent, cfg),
        host=cfg.host,
        port=cfg.port,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
