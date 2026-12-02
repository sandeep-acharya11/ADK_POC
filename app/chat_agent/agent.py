"""The ADK agent definition.

ADK talks to OpenAI through LiteLLM (`google.adk.models.lite_llm.LiteLlm`),
so no Google Cloud project or Vertex AI credentials are needed - only
OPENAI_API_KEY.

The module-level name `root_agent` is an ADK convention: `adk web` and
`adk run` discover an agent package by importing it and looking for that name.
"""

from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm

from app.config import settings


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
# ADK turns a plain Python function into a tool. The docstring and the type
# hints become the schema the model sees, so both are load-bearing - write
# them for the model, not just for humans.


def get_current_time(timezone: str = "UTC") -> dict:
    """Return the current date and time in the given IANA timezone.

    Args:
        timezone: IANA timezone name, e.g. "UTC", "Europe/London",
            "Asia/Kolkata", "America/New_York". Defaults to "UTC".

    Returns:
        A dict with "status" ("ok" or "error"). On success it also has
        "timezone", "iso_datetime" and a human readable "formatted" string.
        On error it has "error_message".
    """
    try:
        tz = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return {
            "status": "error",
            "error_message": (
                f"Unknown timezone {timezone!r}. Use an IANA name such as "
                f"'UTC' or 'Europe/London'."
            ),
        }

    now = datetime.datetime.now(tz)
    return {
        "status": "ok",
        "timezone": timezone,
        "iso_datetime": now.isoformat(),
        "formatted": now.strftime("%A, %d %B %Y at %H:%M:%S %Z"),
    }


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


def _build_model() -> LiteLlm:
    """Create the LiteLLM-backed model used by the agent.

    LiteLLM reads OPENAI_API_KEY (and optionally OPENAI_API_BASE) from the
    process environment. We set them explicitly from Settings so that the
    source of truth stays in one place.
    """
    if settings.openai_api_key:
        os.environ.setdefault("OPENAI_API_KEY", settings.openai_api_key)
    if settings.openai_api_base:
        os.environ.setdefault("OPENAI_API_BASE", settings.openai_api_base)

    return LiteLlm(model=settings.openai_model)


root_agent = Agent(
    name="chat_agent",
    model=_build_model(),
    description="A general purpose conversational assistant.",
    instruction=settings.agent_instruction,
    tools=[get_current_time],
)
