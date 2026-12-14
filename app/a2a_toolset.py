"""Turns the live registry into the supervisor's delegation tools.

ADK resolves a `BaseToolset` by calling `get_tools()`, and with
`disable_invocation_cache=True` it does so before every LLM request rather than
once per agent. That is the hinge the whole design turns on: onboard an agent,
the registry picks up its card, and the supervisor's next LLM request already
carries a tool for it. No restart, no redeploy, no code change.

Each discovered agent becomes:

    AgentTool(RemoteA2aAgent(agent_card=<its well-known card URL>))

`RemoteA2aAgent` is ADK's A2A client: it resolves the card, negotiates the
transport and converts content in both directions. `AgentTool` exposes it to the
model as an ordinary callable tool with a single `request` string, so delegation
costs the model nothing more than a function call.
"""

from __future__ import annotations

import logging
from typing import Optional

from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.tools.agent_tool import AgentTool
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.base_toolset import BaseToolset

from app.registry import AgentRegistry, RegisteredAgent

logger = logging.getLogger(__name__)
PLAN_RECORDED_STATE_KEY = "temp:supervisor_plan_recorded"


class A2AAgentToolset(BaseToolset):
    """Exposes every reachable registered agent as a delegation tool."""

    def __init__(self, registry: AgentRegistry, *, timeout: float = 180.0) -> None:
        # The roster changes while the process runs, so the per-invocation
        # cache has to be off - that cache is keyed on the invocation, and an
        # agent onboarded mid-conversation would otherwise stay invisible.
        super().__init__(disable_invocation_cache=True)
        self._registry = registry
        self._timeout = timeout
        self._cached_version = -1
        self._tools: list[BaseTool] = []
        # tool_name -> (card_url it was built for, the client agent)
        self._remotes: dict[str, tuple[str, RemoteA2aAgent]] = {}

    async def get_tools(
        self, readonly_context: Optional[ReadonlyContext] = None
    ) -> list[BaseTool]:
        if (
            readonly_context is None
            or not readonly_context.state.get(PLAN_RECORDED_STATE_KEY)
        ):
            return []

        version = self._registry.version
        if version != self._cached_version:
            self._rebuild()
            self._cached_version = version
        return list(self._tools)

    def _rebuild(self) -> None:
        live = self._registry.live_agents()
        keep = {entry.tool_name for entry in live}

        # Reuse the client for an agent that has not changed: RemoteA2aAgent
        # holds a pooled httpx client and a resolved card, and throwing that
        # away on every roster change would re-resolve cards needlessly.
        for name in list(self._remotes):
            if name not in keep:
                self._remotes.pop(name, None)

        tools: list[BaseTool] = []
        for entry in live:
            cached = self._remotes.get(entry.tool_name)
            if cached is None or cached[0] != entry.card_url:
                remote = self._build_remote(entry)
                self._remotes[entry.tool_name] = (entry.card_url, remote)
            else:
                remote = cached[1]
                # Keep the advertised description in step with the card.
                remote.description = entry.tool_description()
            tools.append(AgentTool(agent=remote))

        self._tools = tools
        logger.info(
            "Delegation tools rebuilt: %s",
            ", ".join(t.name for t in tools) or "(none)",
        )

    def _build_remote(self, entry: RegisteredAgent) -> RemoteA2aAgent:
        return RemoteA2aAgent(
            name=entry.tool_name,
            description=entry.tool_description(),
            agent_card=entry.card_url,
            timeout=self._timeout,
        )

    async def close(self) -> None:
        """Release the httpx clients ADK opened for each remote agent."""
        for name, (_, remote) in list(self._remotes.items()):
            try:
                await remote.cleanup()
            except Exception:  # pragma: no cover - shutdown best effort
                logger.warning("Cleanup failed for remote agent %r", name, exc_info=True)
        self._remotes.clear()
        self._tools = []
        self._cached_version = -1
