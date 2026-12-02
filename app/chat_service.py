"""Thin async wrapper around the ADK Runner.

The Runner is what actually executes an agent turn: it loads the session,
calls the LLM, dispatches tool calls, appends events back to the session and
yields those events as they happen. This module hides that behind a single
`send_message()` coroutine so the HTTP layer stays trivial.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.genai import types

from app.chat_agent import root_agent
from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class ChatReply:
    session_id: str
    text: str
    tool_calls: list[str]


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


class ChatService:
    def __init__(self) -> None:
        self._session_service = _build_session_service()
        self._runner = Runner(
            app_name=settings.app_name,
            agent=root_agent,
            session_service=self._session_service,
        )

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

    async def send_message(
        self, *, user_id: str, session_id: str | None, message: str
    ) -> ChatReply:
        """Run one conversational turn and return the agent's final answer."""
        resolved_session_id = await self._ensure_session(user_id, session_id)

        content = types.Content(role="user", parts=[types.Part(text=message)])

        final_text_parts: list[str] = []
        tool_calls: list[str] = []

        async for event in self._runner.run_async(
            user_id=user_id,
            session_id=resolved_session_id,
            new_message=content,
        ):
            # Record which tools the agent decided to call - handy for the UI
            # and for showing that ADK's tool loop is really running.
            for call in event.get_function_calls() or []:
                tool_calls.append(call.name)

            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if getattr(part, "text", None):
                        final_text_parts.append(part.text)

        text = "".join(final_text_parts).strip()
        if not text:
            text = "(The agent returned no text for that turn.)"

        return ChatReply(
            session_id=resolved_session_id, text=text, tool_calls=tool_calls
        )

    async def reset_session(self, *, user_id: str, session_id: str) -> None:
        """Delete a session so the next message starts a fresh conversation."""
        await self._session_service.delete_session(
            app_name=settings.app_name,
            user_id=user_id,
            session_id=session_id,
        )
