"""Thin async wrapper around the ADK Runner.

The Runner is what actually executes a supervisor turn: it loads the session,
calls the LLM, dispatches tool calls - including the A2A delegations, which are
tools like any other - appends events back to the session and yields those
events as they happen.

This module hides that behind one `send_message()` coroutine, and on the way
past it harvests two things the HTTP layer wants: the plan the supervisor
recorded, and a trace of which agent it called with what. Both come from the
event stream rather than from a second pass over the session, so the trace is
exactly this turn's.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.genai import types

from app.config import settings
from app.registry import AgentRegistry
from app.supervisor_agent import PLAN_STATE_KEY, root_agent

logger = logging.getLogger(__name__)

# Tools that are supervisor bookkeeping rather than delegation to an agent.
_INTERNAL_TOOLS = {"discover_agents", "record_plan"}


@dataclass
class TraceStep:
    """One tool call the supervisor made during the turn."""

    name: str
    kind: str  # "delegation" | "internal"
    request: str = ""
    status: str = "pending"  # "pending" | "ok" | "error"
    response: str = ""


@dataclass
class ChatReply:
    session_id: str
    text: str
    tool_calls: list[str] = field(default_factory=list)
    plan: dict[str, Any] | None = None
    trace: list[TraceStep] = field(default_factory=list)


def _build_session_service() -> BaseSessionService:
    """In-memory by default; a database-backed service when SESSION_DB_URL is set.

    In-memory sessions live in the replica's process, so with more than one
    replica a user can land on a replica that has never seen their history.
    Set SESSION_DB_URL (or pin min/max replicas to 1) for anything beyond a POC.
    """
    if settings.session_db_url:
        try:
            from google.adk.sessions import DatabaseSessionService
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "SESSION_DB_URL is set but DatabaseSessionService is unavailable. "
                "Install the database extra: pip install 'google-adk[db]'"
            ) from exc

        logger.info("Using DatabaseSessionService for session storage")
        return DatabaseSessionService(db_url=settings.session_db_url)

    logger.info("Using InMemorySessionService for session storage")
    return InMemorySessionService()


def _shorten(value: Any, limit: int = 600) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _request_text(args: dict[str, Any] | None) -> str:
    """The prompt sent to a delegated agent, for display.

    AgentTool declares a single `request` string, but fall back to the whole
    argument dict so a tool with a different shape still shows something.
    """
    if not args:
        return ""
    if "request" in args:
        return _shorten(args["request"])
    return _shorten(args)


def _classify(response: Any) -> tuple[str, str, bool]:
    """Return (status, display text, keep) for a tool's function response."""
    if isinstance(response, dict):
        if response.get("error"):
            return "error", _shorten(response["error"]), True

        status = str(response.get("status", "")).lower()
        if status == "blocked":
            reason = (
                response.get("reason")
                or response.get("error_message")
                or response.get("message")
                or response.get("detail")
            )
            return (
                "blocked",
                _shorten(reason)
                or "Blocked by a guardrail before the agent was dispatched.",
                True,
            )
        if status == "already_answered":
            return "cached", _shorten(response.get("result")), True
        if status == "budget_exhausted":
            return "error", _shorten(response.get("error_message")), True
        if status in {"error", "failed"}:
            return (
                "error",
                _shorten(
                    response.get("error_message")
                    or response.get("message")
                    or response
                ),
                True,
            )
        if "result" in response:
            return "ok", _shorten(response["result"]), True
        return "ok", _shorten(response), True

    return "ok", _shorten(response), True


class ChatService:
    def __init__(self, registry: AgentRegistry) -> None:
        self._registry = registry
        self._session_service = _build_session_service()
        # The one supervisor instance in the process, shared with `adk web`.
        self._agent = root_agent
        self._runner = Runner(
            app_name=settings.app_name,
            agent=self._agent,
            session_service=self._session_service,
        )
        # Last line of defence. The guardrails in guardrails.py stop the loops
        # we know about; this bounds the ones we do not, so a pathological turn
        # fails loudly instead of billing indefinitely.
        self._run_config = RunConfig(max_llm_calls=settings.max_llm_calls_per_turn)

    async def _ensure_session(self, user_id: str, session_id: str | None) -> str:
        """Return an existing session id, creating the session if needed."""
        if session_id:
            existing = await self._session_service.get_session(
                app_name=settings.app_name,
                user_id=user_id,
                session_id=session_id,
            )
            if existing is not None:
                return existing.id

        new_id = session_id or uuid.uuid4().hex
        created = await self._session_service.create_session(
            app_name=settings.app_name,
            user_id=user_id,
            session_id=new_id,
        )
        return created.id

    async def stream_message(
        self, *, user_id: str, session_id: str | None, message: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield live execution events and the completed reply for one turn."""
        resolved_session_id = await self._ensure_session(user_id, session_id)
        yield {"type": "session", "session_id": resolved_session_id}

        content = types.Content(role="user", parts=[types.Part(text=message)])

        final_text_parts: list[str] = []
        tool_calls: list[str] = []
        trace: list[TraceStep] = []
        # Function call ids are what tie a response back to its call; a turn can
        # have several calls to the same agent in flight at once.
        pending: dict[str, TraceStep] = {}
        plan: dict[str, Any] | None = None
        plan_sent = False

        async for event in self._runner.run_async(
            user_id=user_id,
            session_id=resolved_session_id,
            new_message=content,
            run_config=self._run_config,
        ):
            for call in event.get_function_calls() or []:
                tool_calls.append(call.name)
                if call.name == "record_plan":
                    # Captured from the response below, where it is normalised.
                    continue
                kind = "internal" if call.name in _INTERNAL_TOOLS else "delegation"
                step = TraceStep(
                    name=call.name, kind=kind, request=_request_text(call.args)
                )
                trace.append(step)
                if call.id:
                    pending[call.id] = step
                if kind == "delegation":
                    yield {
                        "type": "agent.started",
                        "call_id": call.id or "",
                        "name": call.name,
                        "request": step.request,
                    }

            for response in event.get_function_responses() or []:
                if response.name == "record_plan":
                    recorded = response.response
                    if isinstance(recorded, dict) and isinstance(
                        recorded.get("plan"), dict
                    ):
                        plan = recorded["plan"]
                        plan_sent = True
                        yield {"type": "plan", "plan": plan}
                    continue
                step = pending.pop(response.id or "", None)
                if step is None:
                    continue
                step.status, step.response, keep = _classify(response.response)
                if step.kind == "delegation":
                    yield {
                        "type": "agent.completed",
                        "call_id": response.id or "",
                        "name": step.name,
                        "status": step.status,
                        "response": step.response,
                    }
                if not keep:
                    trace.remove(step)

            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if getattr(part, "text", None):
                        final_text_parts.append(part.text)

        # A call with no matching response means the turn ended mid-flight.
        for call_id, step in pending.items():
            step.status = "error"
            step.response = "No response was returned for this call."
            if step.kind == "delegation":
                yield {
                    "type": "agent.completed",
                    "call_id": call_id,
                    "name": step.name,
                    "status": step.status,
                    "response": step.response,
                }

        if plan is None:
            plan = await self._plan_from_state(user_id, resolved_session_id)
        if plan is not None and not plan_sent:
            yield {"type": "plan", "plan": plan}

        text = "".join(final_text_parts).strip()
        if not text:
            text = "(The supervisor returned no text for that turn.)"

        yield {
            "type": "done",
            "session_id": resolved_session_id,
            "reply": text,
            "tool_calls": tool_calls,
            "plan": plan,
            "trace": [vars(step).copy() for step in trace],
        }

    async def send_message(
        self, *, user_id: str, session_id: str | None, message: str
    ) -> ChatReply:
        """Run one orchestrated turn and return the supervisor's final answer."""
        async for event in self.stream_message(
            user_id=user_id, session_id=session_id, message=message
        ):
            if event["type"] == "done":
                return ChatReply(
                    session_id=event["session_id"],
                    text=event["reply"],
                    tool_calls=event["tool_calls"],
                    plan=event["plan"],
                    trace=[TraceStep(**step) for step in event["trace"]],
                )
        raise RuntimeError("The supervisor stream ended without a final reply.")

    async def _plan_from_state(
        self, user_id: str, session_id: str
    ) -> dict[str, Any] | None:
        """Fall back to session state when the plan was not seen in the stream."""
        try:
            session = await self._session_service.get_session(
                app_name=settings.app_name,
                user_id=user_id,
                session_id=session_id,
            )
        except Exception:  # pragma: no cover - the plan is a nicety, not the answer
            logger.debug("Could not read session state for the plan", exc_info=True)
            return None
        if session is None:
            return None
        stored = session.state.get(PLAN_STATE_KEY)
        return stored if isinstance(stored, dict) else None

    async def reset_session(self, *, user_id: str, session_id: str) -> None:
        """Delete a session so the next message starts a fresh conversation."""
        await self._session_service.delete_session(
            app_name=settings.app_name,
            user_id=user_id,
            session_id=session_id,
        )

    async def aclose(self) -> None:
        """Release the A2A clients held by the delegation toolset."""
        for toolset in getattr(self._agent, "tools", []):
            close = getattr(toolset, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # pragma: no cover - shutdown best effort
                    logger.warning("Toolset cleanup failed", exc_info=True)
