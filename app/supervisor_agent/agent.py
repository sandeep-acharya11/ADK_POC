"""The supervisor: an LlmAgent that plans, then delegates over A2A.

Three things make it an orchestrator rather than a chatbot with extra tools:

  * its instruction is a *callable*, re-rendered before every LLM request, so
    the roster of connected agents it sees is always the live one;
  * its tools include `A2AAgentToolset`, which materialises one delegation tool
    per registered agent, also per request;
  * `record_plan` forces the plan into the open before any delegation happens,
    which is what gives the UI something to show and gives us a trace to debug.

The module-level `root_agent` name is an ADK convention - `adk web` and
`adk run` import the package and look for it.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from google.adk.agents import Agent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.models.lite_llm import LiteLlm
from google.adk.tools.tool_context import ToolContext

from app.a2a_toolset import A2AAgentToolset, PLAN_RECORDED_STATE_KEY
from app.config import settings
from app.registry import AgentRegistry
from app.supervisor_agent.guardrails import DelegationGuard

logger = logging.getLogger(__name__)

# Session-state key the plan is written to. ADK persists state alongside the
# session, so the plan survives the turn and the API layer can read it back.
PLAN_STATE_KEY = "supervisor_plan"


def build_supervisor(registry: AgentRegistry) -> Agent:
    """Create the supervisor agent bound to a specific registry."""

    toolset = A2AAgentToolset(registry, timeout=settings.a2a_timeout_seconds)
    guard = DelegationGuard(max_delegations=settings.max_delegations_per_turn)

    # ----------------------------------------------------------------------
    # Tools
    # ----------------------------------------------------------------------
    # ADK derives each tool's schema from its signature and docstring, so both
    # are written for the model first and humans second.

    async def discover_agents(refresh: bool = False) -> dict[str, Any]:
        """List the specialist agents currently connected over A2A.

        Call this when you need to know exactly what is available, or when the
        user asks for a capability you do not see in your roster - an agent may
        have been onboarded moments ago.

        Args:
            refresh: Re-fetch every agent's card from its service before
                answering. Use True when looking for a newly onboarded agent or
                when an agent appears unreachable. Slower, so default to False.

        Returns:
            A dict with "count" and "agents". Each agent has "tool_name" (the
            exact name to call it by), "description", "skills", "status" and
            "url". Only agents whose status is "live" can be called.
        """
        if refresh:
            await registry.refresh()
        agents = registry.all_agents()
        return {
            "count": len(agents),
            "live_count": sum(1 for a in agents if a.status == "live"),
            "agents": [
                {
                    "tool_name": a.tool_name,
                    "card_name": a.card_name,
                    "description": a.description,
                    "skills": [
                        {"name": s.name, "description": s.description, "tags": s.tags}
                        for s in a.skills
                    ],
                    "status": a.status,
                    "url": a.base_url,
                    "last_error": a.last_error or None,
                }
                for a in agents
            ],
        }

    def record_plan(
        goal: str, steps: list[str], tool_context: ToolContext
    ) -> dict[str, Any]:
        """Record the plan for this request before you start executing it.

        Call this exactly once per user turn, after you know which agents you
        need and before you call any of them.

        Args:
            goal: One sentence stating what the user actually wants.
            steps: The ordered steps. Format each as
                "<agent_tool_name> | <the self-contained request to send it>",
                using "supervisor | ..." for a step you handle yourself.

        Returns:
            A dict with "status" and the normalised "plan" that was stored.
        """
        if not steps:
            return {
                "status": "error",
                "error_message": "A plan needs at least one step.",
            }

        known = {a.tool_name for a in registry.live_agents()} | {"supervisor"}
        parsed: list[dict[str, Any]] = []
        unknown: list[str] = []

        for index, raw in enumerate(steps, start=1):
            agent_name, _, action = str(raw).partition("|")
            agent_name = agent_name.strip() or "supervisor"
            action = action.strip() or str(raw).strip()
            if agent_name not in known:
                unknown.append(agent_name)
            parsed.append({"step": index, "agent": agent_name, "action": action})

        plan = {"goal": goal.strip(), "steps": parsed}
        tool_context.state[PLAN_STATE_KEY] = plan
        tool_context.state[PLAN_RECORDED_STATE_KEY] = True

        if unknown:
            # Not an error: the model still gets its plan recorded, but it is
            # told plainly that some names do not exist, before it tries to
            # call them and gets a harder-to-read failure.
            return {
                "status": "warning",
                "plan": plan,
                "error_message": (
                    f"These names are not connected agents: {', '.join(sorted(set(unknown)))}. "
                    "Call discover_agents(refresh=True) and re-plan with real "
                    "tool names, or handle those steps yourself as 'supervisor'."
                ),
            }

        return {"status": "ok", "plan": plan}

    # ----------------------------------------------------------------------
    # Instruction
    # ----------------------------------------------------------------------

    def instruction_provider(_: ReadonlyContext) -> str:
        """Render the system prompt fresh for every LLM request.

        The roster is interpolated rather than appended by a tool call so the
        model starts the turn already knowing who is on the team - it only has
        to call discover_agents when it wants more detail or a refresh.
        """
        return (
            f"{settings.supervisor_instruction}\n\n"
            "# Connected agents\n"
            "Each name below is a tool you can call directly. The list is live: "
            "it reflects every agent registered with this supervisor right now.\n\n"
            f"{registry.roster_text()}\n"
        )

    return Agent(
        name="supervisor",
        model=_build_model(),
        description=(
            "Orchestrator that plans a goal and delegates the steps to "
            "specialist agents discovered over A2A."
        ),
        instruction=instruction_provider,
        tools=[discover_agents, record_plan, toolset],
        # Plan-first, no-repeats and the delegation budget are enforced here
        # rather than asked for in the prompt; see guardrails.py.
        before_tool_callback=guard.before_tool,
        after_tool_callback=guard.after_tool,
    )


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


def _build_model() -> LiteLlm:
    """Create the LiteLLM-backed model used by the supervisor.

    LiteLLM reads OPENAI_API_KEY (and optionally OPENAI_API_BASE) from the
    process environment. We set them explicitly from Settings so that the
    source of truth stays in one place.
    """
    if settings.openai_api_key:
        os.environ.setdefault("OPENAI_API_KEY", settings.openai_api_key)
    if settings.openai_api_base:
        os.environ.setdefault("OPENAI_API_BASE", settings.openai_api_base)

    return LiteLlm(model=settings.openai_model)
