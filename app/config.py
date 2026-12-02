"""Central configuration, read once from environment variables.

Every value can be overridden with an env var, which is how the Azure Container
App supplies configuration (plain env vars) and secrets (secret-backed env vars).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

try:  # Local development convenience; absent or a no-op inside the container.
    from dotenv import load_dotenv

    load_dotenv(override=False)
except ImportError:  # pragma: no cover
    pass


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    # --- Agent / LLM -------------------------------------------------------
    app_name: str = field(default_factory=lambda: _env("APP_NAME", "adk-chat"))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    # LiteLLM model string. The "openai/" prefix tells LiteLLM which provider
    # to route to, e.g. openai/gpt-4o-mini, openai/gpt-4o, openai/o4-mini.
    openai_model: str = field(
        default_factory=lambda: _env("OPENAI_MODEL", "openai/gpt-4o-mini")
    )
    # Optional: point at Azure OpenAI or any OpenAI-compatible gateway.
    openai_api_base: str = field(default_factory=lambda: _env("OPENAI_API_BASE"))
    agent_instruction: str = field(
        default_factory=lambda: _env(
            "AGENT_INSTRUCTION",
            (
                "You are a helpful, concise assistant running on Google ADK. "
                "Answer in plain language. When the user asks about the current "
                "date or time, call the get_current_time tool instead of guessing. "
                "If you do not know something, say so."
            ),
        )
    )

    # --- HTTP server -------------------------------------------------------
    port: int = field(default_factory=lambda: _env_int("PORT", 8080))
    # Comma-separated list, or "*" for any origin.
    allowed_origins: str = field(default_factory=lambda: _env("ALLOWED_ORIGINS", "*"))

    # --- Session storage ---------------------------------------------------
    # Empty  -> in-memory sessions (fine for a POC / single replica).
    # Set to a SQLAlchemy async URL for persistence across replicas, e.g.
    #   postgresql+asyncpg://user:pass@host:5432/adk
    session_db_url: str = field(default_factory=lambda: _env("SESSION_DB_URL"))

    def origins_list(self) -> list[str]:
        if self.allowed_origins in ("", "*"):
            return ["*"]
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


settings = Settings()
