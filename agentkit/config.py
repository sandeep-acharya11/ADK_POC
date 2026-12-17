"""Environment-driven configuration for an agent served by `agentkit`.

Everything here has a working default except the model key, so a new agent
needs no configuration file of its own - just env vars, which is how both
docker-compose and Azure Container Apps supply settings.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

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


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AgentSettings:
    # --- LLM ---------------------------------------------------------------
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_model: str = field(
        default_factory=lambda: _env("OPENAI_MODEL", "openai/gpt-4o-mini")
    )
    openai_api_base: str = field(default_factory=lambda: _env("OPENAI_API_BASE"))

    # --- Serving -----------------------------------------------------------
    host: str = field(default_factory=lambda: _env("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("PORT", 8080))

    # Where *other services* reach this agent. Inside docker-compose that is
    # http://<service-name>:8080; on Azure Container Apps it is the app's
    # https FQDN. It is not derivable from inside the container, which is why
    # it has to be configured.
    public_url: str = field(default_factory=lambda: _env("AGENT_PUBLIC_URL"))

    # --- Registration ------------------------------------------------------
    # Base URL of the supervisor. Empty disables self-registration, leaving
    # the agent a perfectly good standalone A2A service that someone else can
    # register by hand.
    supervisor_url: str = field(default_factory=lambda: _env("SUPERVISOR_URL"))
    registry_token: str = field(default_factory=lambda: _env("REGISTRY_TOKEN"))
    register_interval_seconds: int = field(
        default_factory=lambda: _env_int("REGISTER_INTERVAL_SECONDS", 30)
    )
    register_timeout: int = field(
        default_factory=lambda: _env_int("REGISTER_TIMEOUT_SECONDS", 10)
    )
    # Keep serving even if the supervisor never answers. An agent that exits
    # because a dependency is down turns one outage into two.
    register_required: bool = field(
        default_factory=lambda: _env_bool("REGISTER_REQUIRED", False)
    )
    agent_card: str | None = None
    drift_evaluation_file: str | None = field(
        default_factory=lambda: _env("DRIFT_EVALUATION_FILE") or None
    )

    def resolved_public_url(self) -> str:
        """The externally reachable base URL, falling back to the bind address."""
        if self.public_url:
            return self.public_url.rstrip("/")
        host = "localhost" if self.host in ("0.0.0.0", "::", "") else self.host
        return f"http://{host}:{self.port}"

    def card_url_parts(self) -> tuple[str, str, int]:
        """(protocol, host, port) to advertise on the A2A agent card.

        ADK composes the card's RPC url as "<protocol>://<host>:<port>/", so
        these have to describe how *callers* reach the agent, not how it binds.
        """
        parsed = urlsplit(self.resolved_public_url())
        protocol = parsed.scheme or "http"
        hostname = parsed.hostname or "localhost"
        port = parsed.port or (443 if protocol == "https" else 80)
        return protocol, hostname, port


settings = AgentSettings()
