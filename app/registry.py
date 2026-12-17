"""The A2A agent registry.

This is the directory the supervisor orchestrates against. An agent becomes
usable in three interchangeable ways:

  * it POSTs its own base URL to /api/registry/agents when it starts up
    (what `agentkit` does, and the path that makes onboarding one step);
  * an operator POSTs the URL by hand, or with scripts/register_agent.ps1;
  * the URL is listed in A2A_AGENT_URLS and seeded at supervisor startup.

All three end in the same place: the registry fetches the agent's A2A card
from `<base_url>/.well-known/agent-card.json`, and that card - not anything
configured here - is the source of truth for the agent's name, description and
skills. Nothing about an agent is hard-coded in the supervisor.

`version` increments on every change to the roster. The toolset watches it to
know when to rebuild the supervisor's tools, which is what makes a freshly
onboarded agent callable without restarting anything.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import httpx

logger = logging.getLogger(__name__)

WELL_KNOWN_CARD_PATH = "/.well-known/agent-card.json"

_NON_IDENTIFIER = re.compile(r"[^a-z0-9_]+")

STATUS_LIVE = "live"
STATUS_UNREACHABLE = "unreachable"

_STANDARD_CARD_FIELDS = frozenset(
    {
        "additionalInterfaces",
        "capabilities",
        "defaultInputModes",
        "defaultOutputModes",
        "description",
        "documentationUrl",
        "icon",
        "name",
        "preferredTransport",
        "protocolVersion",
        "protocol_version",
        "provider",
        "security",
        "securitySchemes",
        "signatures",
        "skills",
        "supportedInterfaces",
        "url",
        "version",
    }
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_ts(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def tool_name_for(card_name: str, base_url: str) -> str:
    """Turn an agent card name into something an LLM can call as a tool.

    Card names are free text ("Weather Agent", "billing-v2"), but a tool name
    has to be a plain identifier. Collapsing to snake_case keeps the mapping
    readable and stable, which matters because the model refers to agents by
    this name and users see it in the plan.
    """
    candidate = _NON_IDENTIFIER.sub("_", (card_name or "").strip().lower()).strip("_")
    if not candidate or candidate[0].isdigit():
        # Fall back to the host so two unnamed agents still get distinct names.
        host = httpx.URL(base_url).host or "agent"
        suffix = _NON_IDENTIFIER.sub("_", host.lower()).strip("_")
        candidate = f"agent_{suffix}" if not candidate else f"a_{candidate}"
    return candidate[:63]


class RegistryError(RuntimeError):
    """Raised when an agent cannot be registered."""


@dataclass
class AgentSkill:
    name: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)


@dataclass
class RegisteredAgent:
    """One onboarded agent, as the supervisor knows it."""

    tool_name: str
    card_name: str
    base_url: str
    card_url: str
    description: str = ""
    version: str = ""
    protocol_version: str = ""
    skills: list[AgentSkill] = field(default_factory=list)
    status: str = STATUS_LIVE
    source: str = "api"
    registered_at: str = field(default_factory=_now)
    last_seen_at: str = field(default_factory=_now)
    last_error: str = ""
    customTags: list[str] = field(default_factory=list)
    custom_fields: dict[str, Any] = field(default_factory=dict)
    drift_evaluation: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RegisteredAgent:
        payload = dict(data)
        payload["skills"] = [
            AgentSkill(**s) if isinstance(s, dict) else s
            for s in payload.get("skills") or []
        ]
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in payload.items() if k in known})

    def summary_line(self) -> str:
        """One line describing the agent, for the supervisor's prompt."""
        skills = ", ".join(s.name for s in self.skills if s.name)
        detail = self.description.strip() or "(no description on its card)"
        if skills:
            detail = f"{detail} Skills: {skills}."
        return f"- {self.tool_name}: {detail}"

    def tool_description(self) -> str:
        """The description the model sees on the delegation tool itself.

        Skill summaries are deliberately clipped to their first line. An A2A
        card built from an ADK agent carries each tool's whole docstring,
        Args section included, and leaving those in teaches the caller to send
        the remote agent's internal parameters instead of a sentence - which
        is exactly the failure this wording exists to prevent.
        """
        parts = [self.description.strip() or f"Remote A2A agent '{self.card_name}'."]

        summaries = [
            f"{skill.name} ({_first_line(skill.description)})"
            if skill.description
            else skill.name
            for skill in self.skills
            if skill.name
        ]
        if summaries:
            parts.append("It can: " + "; ".join(summaries) + ".")

        parts.append(
            "Call it with a single argument, `request`: one plain-English "
            "instruction containing every fact it needs. It has no memory of "
            "earlier calls and cannot see the conversation. Do not pass its "
            "internal tool parameters."
        )
        return " ".join(parts)


def _first_line(text: str) -> str:
    """The summary line of a docstring-shaped description.

    ADK publishes a tool's full docstring as the skill description, so stop at
    the first blank line or at the Args: section, whichever comes first.
    """
    cleaned = (text or "").strip()
    for marker in ("\n\nArgs:", "\nArgs:", "\n\nReturns:", "\nReturns:", "\n\n"):
        index = cleaned.find(marker)
        if index != -1:
            cleaned = cleaned[:index]
    return " ".join(cleaned.split())


def _coerce_skills(raw: Any, card_description: str = "") -> list[AgentSkill]:
    """Read the card's skills, dropping the synthetic agent-level one.

    ADK's card builder emits one skill per tool plus a skill named "model"
    that just repeats the agent's own description. Carrying that through would
    list every agent as having a skill called "model", which tells a reader
    nothing and costs prompt space on every turn.
    """
    normalized_card_description = " ".join((card_description or "").split())
    skills: list[AgentSkill] = []

    for item in raw or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("id") or "")
        description = str(item.get("description") or "")
        if (
            name == "model"
            and normalized_card_description
            and " ".join(description.split()) == normalized_card_description
        ):
            continue
        skills.append(
            AgentSkill(
                name=name,
                description=description,
                tags=[str(t) for t in item.get("tags") or []],
                examples=[str(e) for e in item.get("examples") or []],
            )
        )
    return skills


class AgentRegistry:
    """Thread-safe-enough (single event loop) roster of A2A agents."""

    def __init__(
        self,
        *,
        fetch_timeout: float = 10.0,
        refresh_seconds: int = 60,
        ttl_seconds: int = 0,
        state_file: str = "",
    ) -> None:
        self._agents: dict[str, RegisteredAgent] = {}
        self._version = 0
        self._lock = asyncio.Lock()
        self._fetch_timeout = fetch_timeout
        self._refresh_seconds = refresh_seconds
        self._ttl_seconds = ttl_seconds
        self._state_path = Path(state_file) if state_file else None
        self._refresh_task: asyncio.Task[None] | None = None

    # -- reads --------------------------------------------------------------

    @property
    def version(self) -> int:
        """Bumped on every roster change; the toolset's cache key."""
        return self._version

    def all_agents(self) -> list[RegisteredAgent]:
        return sorted(self._agents.values(), key=lambda a: a.tool_name)

    def live_agents(self) -> list[RegisteredAgent]:
        return [a for a in self.all_agents() if a.status == STATUS_LIVE]

    def get(self, tool_name: str) -> RegisteredAgent | None:
        return self._agents.get(tool_name)

    def roster_text(self) -> str:
        """The roster block injected into the supervisor's instruction."""
        live = self.live_agents()
        if not live:
            return (
                "No agents are connected right now. Tell the user that no "
                "specialist agents are available, and that onboarding one "
                "makes it appear here within a minute."
            )
        lines = [a.summary_line() for a in live]
        unreachable = [a for a in self.all_agents() if a.status != STATUS_LIVE]
        if unreachable:
            names = ", ".join(a.tool_name for a in unreachable)
            lines.append(f"(Currently unreachable, do not call: {names}.)")
        return "\n".join(lines)

    # -- writes -------------------------------------------------------------

    async def register(
        self,
        base_url: str,
        *,
        source: str = "api",
        card_path: str = WELL_KNOWN_CARD_PATH,
    ) -> RegisteredAgent:
        """Fetch an agent's card and add or update it in the roster.

        Registration is idempotent: an agent that heartbeats every 30 seconds
        just refreshes its own entry, and only a genuine change to the card
        bumps the roster version.
        """
        base = base_url.strip().rstrip("/")
        if not base:
            raise RegistryError("base_url is required.")
        if not base.startswith(("http://", "https://")):
            raise RegistryError(
                f"base_url must start with http:// or https://, got {base_url!r}."
            )

        card_url = f"{base}/{card_path.lstrip('/')}"
        card = await self._fetch_card(card_url)

        card_name = str(card.get("name") or "").strip()
        tool_name = tool_name_for(card_name, base)
        card_description = str(card.get("description") or "").strip()
        raw_custom_tags = card.get("customTags")

        entry = RegisteredAgent(
            tool_name=tool_name,
            card_name=card_name or tool_name,
            base_url=base,
            card_url=card_url,
            description=card_description,
            version=str(card.get("version") or ""),
            protocol_version=str(
                card.get("protocolVersion") or card.get("protocol_version") or ""
            ),
            skills=_coerce_skills(card.get("skills"), card_description),
            status=STATUS_LIVE,
            source=source,
            customTags=(
                [str(tag) for tag in raw_custom_tags]
                if isinstance(raw_custom_tags, list)
                else []
            ),
            custom_fields={
                key: value
                for key, value in card.items()
                if key not in _STANDARD_CARD_FIELDS
            },
        )

        async with self._lock:
            previous = self._agents.get(tool_name)
            if previous is not None:
                entry.registered_at = previous.registered_at
                entry.drift_evaluation = previous.drift_evaluation
                if previous.base_url != base:
                    logger.info(
                        "Agent %r moved from %s to %s",
                        tool_name,
                        previous.base_url,
                        base,
                    )
            self._agents[tool_name] = entry
            # Drop any other entry pointing at the same URL: the unreachable
            # placeholder left by seeding, or the old name of an agent that
            # renamed itself on its card.
            superseded = [
                name
                for name, other in self._agents.items()
                if name != tool_name and other.base_url == base
            ]
            for name in superseded:
                del self._agents[name]
                logger.info("Agent %r superseded by %r at %s", name, tool_name, base)

            changed = (
                previous is None
                or bool(superseded)
                or _materially_differs(previous, entry)
            )
            if changed:
                self._bump()
                logger.info(
                    "Registered agent %r (%s) at %s via %s",
                    tool_name,
                    entry.card_name,
                    base,
                    source,
                )
            self._persist()

        return entry

    async def record_drift_evaluation(
        self, tool_name: str, evaluation: dict[str, Any]
    ) -> bool:
        async with self._lock:
            entry = self._agents.get(tool_name)
            if entry is None:
                return False
            entry.drift_evaluation = evaluation
            self._persist()
        return True

    async def deregister(self, tool_name: str) -> bool:
        async with self._lock:
            removed = self._agents.pop(tool_name, None)
            if removed is None:
                return False
            self._bump()
            self._persist()
        logger.info("Deregistered agent %r", tool_name)
        return True

    async def seed(self, base_urls: Iterable[str]) -> None:
        """Register the statically configured agents, tolerating failures.

        A seed URL that is down at startup is not fatal: the entry is recorded
        as unreachable and the background refresh picks it up when it comes up.
        """
        for url in base_urls:
            try:
                await self.register(url, source="seed")
            except RegistryError as exc:
                logger.warning("Seed agent %s is not reachable yet: %s", url, exc)
                await self._record_seed_placeholder(url, str(exc))

    async def refresh(self) -> list[RegisteredAgent]:
        """Re-fetch every card, update liveness, and evict expired agents.

        Re-registering is what revives an agent that was marked unreachable,
        and it also picks up a redeployed agent whose card gained a new skill.
        """
        for entry in self.all_agents():
            try:
                await self.register(entry.base_url, source=entry.source)
            except RegistryError as exc:
                await self._mark_unreachable(entry.tool_name, str(exc))
        await self._evict_expired()
        return self.all_agents()

    # -- background task ----------------------------------------------------

    async def start_refresh_loop(self) -> None:
        if self._refresh_seconds <= 0 or self._refresh_task is not None:
            return

        async def _loop() -> None:
            while True:
                try:
                    await asyncio.sleep(self._refresh_seconds)
                    await self.refresh()
                except asyncio.CancelledError:
                    raise
                except Exception:  # pragma: no cover - never kill the loop
                    logger.exception("Registry refresh failed; will retry")

        self._refresh_task = asyncio.create_task(_loop(), name="registry-refresh")

    async def aclose(self) -> None:
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            try:
                await self._refresh_task
            except asyncio.CancelledError:
                pass
            self._refresh_task = None

    # -- persistence --------------------------------------------------------

    def load_from_disk(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read registry state file: %s", exc)
            return
        for item in raw.get("agents", []):
            try:
                entry = RegisteredAgent.from_dict(item)
            except TypeError as exc:
                logger.warning("Skipping malformed registry entry: %s", exc)
                continue
            # Liveness is not persisted knowledge; the next refresh decides.
            entry.status = STATUS_UNREACHABLE
            entry.last_error = "Not yet re-checked since supervisor restart."
            self._agents[entry.tool_name] = entry
        if self._agents:
            self._bump()
            logger.info("Restored %d agent(s) from %s", len(self._agents), self._state_path)

    def _persist(self) -> None:
        if self._state_path is None:
            return
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"agents": [a.to_dict() for a in self.all_agents()]}
            tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self._state_path)
        except OSError as exc:  # pragma: no cover - best effort only
            logger.warning("Could not write registry state file: %s", exc)

    # -- internals ----------------------------------------------------------

    def _bump(self) -> None:
        self._version += 1

    async def _fetch_card(self, card_url: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self._fetch_timeout, follow_redirects=True
            ) as client:
                response = await client.get(card_url)
                response.raise_for_status()
                card = response.json()
        except httpx.HTTPStatusError as exc:
            raise RegistryError(
                f"{card_url} returned HTTP {exc.response.status_code}."
            ) from exc
        except httpx.HTTPError as exc:
            raise RegistryError(f"Could not reach {card_url}: {exc}") from exc
        except ValueError as exc:
            raise RegistryError(f"{card_url} did not return JSON: {exc}") from exc

        if not isinstance(card, dict):
            raise RegistryError(f"{card_url} returned a {type(card).__name__}, not an agent card.")
        if not card.get("name"):
            raise RegistryError(f"{card_url} has no 'name' field; it is not an A2A agent card.")
        return card

    async def _mark_unreachable(self, tool_name: str, error: str) -> None:
        async with self._lock:
            entry = self._agents.get(tool_name)
            if entry is None or entry.status == STATUS_UNREACHABLE:
                if entry is not None:
                    entry.last_error = error
                return
            entry.status = STATUS_UNREACHABLE
            entry.last_error = error
            self._bump()
            self._persist()
        logger.warning("Agent %r is unreachable: %s", tool_name, error)

    async def _record_seed_placeholder(self, base_url: str, error: str) -> None:
        base = base_url.strip().rstrip("/")
        host = httpx.URL(base).host or base
        tool_name = tool_name_for(f"pending {host}", base)
        async with self._lock:
            if tool_name in self._agents:
                return
            self._agents[tool_name] = RegisteredAgent(
                tool_name=tool_name,
                card_name=base,
                base_url=base,
                card_url=f"{base}{WELL_KNOWN_CARD_PATH}",
                description="Seeded agent that has not answered yet.",
                status=STATUS_UNREACHABLE,
                source="seed",
                last_error=error,
            )
            self._bump()
            self._persist()

    async def _evict_expired(self) -> None:
        if self._ttl_seconds <= 0:
            return
        now = datetime.now(timezone.utc)
        stale: list[str] = []
        for entry in self.all_agents():
            if entry.status == STATUS_LIVE:
                continue
            seen = _parse_ts(entry.last_seen_at)
            if seen is None:
                continue
            if (now - seen).total_seconds() > self._ttl_seconds:
                stale.append(entry.tool_name)
        for tool_name in stale:
            logger.info("Evicting agent %r after %ss unreachable", tool_name, self._ttl_seconds)
            await self.deregister(tool_name)


def _materially_differs(old: RegisteredAgent, new: RegisteredAgent) -> bool:
    """Ignore heartbeat-only churn so repeat registrations stay cheap.

    Without this, an agent heartbeating every 30s would bump the roster version
    every 30s, and the toolset would rebuild every remote agent connection for
    no reason.
    """
    return (
        old.base_url != new.base_url
        or old.card_url != new.card_url
        or old.card_name != new.card_name
        or old.description != new.description
        or old.version != new.version
        or old.status != new.status
        or [asdict(s) for s in old.skills] != [asdict(s) for s in new.skills]
        or old.customTags != new.customTags
        or old.custom_fields != new.custom_fields
    )
