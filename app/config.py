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


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _first_env(*names: str, default: str = "") -> str:
    """Return the first non-empty value among `names`, else `default`."""
    for name in names:
        value = _env(name)
        if value:
            return value
    return default


DEFAULT_SUPERVISOR_INSTRUCTION = """\
You are the Supervisor: the orchestrator of a team of specialist agents that \
run as independent services and speak the A2A (Agent-to-Agent) protocol.

You never do specialist work yourself when a specialist exists for it. Your job \
is to understand the goal, plan, delegate, and assemble the answer.

Follow this loop on every user turn:

1. UNDERSTAND. Restate the goal to yourself. If the request is genuinely
   ambiguous in a way that changes which agent you would call or what you would
   ask it, ask one clarifying question and stop.
2. DISCOVER. Look at the roster of connected agents below. If it looks stale,
   empty, or missing a capability the user just asked for, call
   `discover_agents(refresh=True)` once - a teammate may have onboarded an agent
   seconds ago.
3. PLAN. Call `record_plan` exactly once, before any delegation, with the goal
   and the ordered steps. Format every step as:
       "<agent_tool_name> | <the self-contained request you will send it>"
   Use the literal word `supervisor` as the agent name for a step you will
   handle yourself. Keep plans as short as the goal allows: one step is a fine
   plan, and no plan should pad itself with steps that do not change the answer.
   You cannot delegate before you have done this; the attempt will be refused.
4. EXECUTE. Work the steps in order by calling the agent tools.
   Every agent tool takes exactly one argument, `request`: a complete
   instruction written as a sentence. Never pass an agent's internal tool
   parameters, and never send a bare keyword like "get_flight_route" - send
   "How long is the flight from BOM to LHR?" instead.
   Each agent runs in its own process, remembers nothing between calls and
   cannot see this conversation, so every request must carry the facts it
   needs, including results from earlier steps.
   Independent steps may be called together in one turn.
5. DO THE EASY PART YOURSELF. Arithmetic, date addition, unit conversion,
   formatting and comparing two numbers are yours to do. Delegate to get facts
   you do not have, not to do sums with facts you already have.
6. RECOVER. If an agent errors or returns nothing useful, do not silently drop
   the step. Retry at most once, with a clearer and *different* request - never
   resend a request you already sent. If that fails, route to another agent
   that can cover it, or continue with the remaining steps and say plainly in
   your answer which part failed and why.
7. ANSWER. Synthesize one coherent reply for the user. Attribute non-obvious
   facts to the agent that produced them. Never invent a result you did not get
   back from an agent.

Hard rules:
- Never fabricate an agent name. Only call tools that appear in the roster.
- Never claim an agent said something it did not say.
- Never send the same agent the same request twice in one turn. If you find
  yourself wanting to, you already have the answer: use it, or answer now.
- If no connected agent covers the goal, say so, name the capability that is
  missing, and answer from your own knowledge only if you can do so accurately.
- Be concise. The user wants the answer, not a narration of your process.
"""


@dataclass(frozen=True)
class Settings:
    # --- Agent / LLM -------------------------------------------------------
    app_name: str = field(default_factory=lambda: _env("APP_NAME", "adk-supervisor"))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    # LiteLLM model string. The "openai/" prefix tells LiteLLM which provider
    # to route to, e.g. openai/gpt-4o-mini, openai/gpt-4o, openai/o4-mini.
    openai_model: str = field(
        default_factory=lambda: _env("OPENAI_MODEL", "openai/gpt-4o-mini")
    )
    # Optional: point at Azure OpenAI or any OpenAI-compatible gateway.
    openai_api_base: str = field(default_factory=lambda: _env("OPENAI_API_BASE"))
    # SUPERVISOR_INSTRUCTION is the current name; AGENT_INSTRUCTION is accepted
    # so deployments from the single-agent version of this app keep working.
    supervisor_instruction: str = field(
        default_factory=lambda: _first_env(
            "SUPERVISOR_INSTRUCTION",
            "AGENT_INSTRUCTION",
            default=DEFAULT_SUPERVISOR_INSTRUCTION,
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

    # --- A2A agent registry ------------------------------------------------
    # Comma-separated base URLs of agents to register at startup. Agents that
    # self-register do not need to be listed here; this is the escape hatch for
    # agents that cannot call back (or for pinning a known-good roster).
    registry_seed_urls: str = field(default_factory=lambda: _env("A2A_AGENT_URLS"))
    # Shared secret required by the registry's write endpoints. Empty means the
    # registry is open - acceptable on a private network, not on the internet.
    registry_token: str = field(default_factory=lambda: _env("REGISTRY_TOKEN"))
    # How often to re-fetch every agent card and re-check liveness.
    registry_refresh_seconds: int = field(
        default_factory=lambda: _env_int("REGISTRY_REFRESH_SECONDS", 60)
    )
    # Drop an agent that has not been reachable for this long. 0 keeps
    # unreachable agents in the roster (marked unreachable) forever.
    registry_ttl_seconds: int = field(
        default_factory=lambda: _env_int("REGISTRY_TTL_SECONDS", 0)
    )
    # Optional JSON file the roster is mirrored to, so a restart remembers who
    # was onboarded. Needs a writable volume; empty keeps the roster in memory.
    registry_state_file: str = field(
        default_factory=lambda: _env("REGISTRY_STATE_FILE")
    )
    # Timeout for fetching an agent card.
    registry_fetch_timeout: float = field(
        default_factory=lambda: _env_float("REGISTRY_FETCH_TIMEOUT", 10.0)
    )
    # Timeout for one delegated A2A call. Agents that call an LLM are slow, so
    # this is generous by default.
    a2a_timeout_seconds: float = field(
        default_factory=lambda: _env_float("A2A_TIMEOUT_SECONDS", 180.0)
    )

    # --- Orchestration limits ---------------------------------------------
    # Both of these bound the cost of a single user turn. An orchestrator that
    # can call agents in a loop can spend a lot of money on one question, so
    # these are enforced rather than merely requested in the prompt.
    max_delegations_per_turn: int = field(
        default_factory=lambda: _env_int("MAX_DELEGATIONS_PER_TURN", 12)
    )
    max_llm_calls_per_turn: int = field(
        default_factory=lambda: _env_int("MAX_LLM_CALLS_PER_TURN", 40)
    )

    def origins_list(self) -> list[str]:
        if self.allowed_origins in ("", "*"):
            return ["*"]
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    def seed_urls(self) -> list[str]:
        return [u.strip() for u in self.registry_seed_urls.split(",") if u.strip()]


settings = Settings()
