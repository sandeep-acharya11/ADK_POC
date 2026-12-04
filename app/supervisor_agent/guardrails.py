"""Guardrails that keep orchestration from going round in circles.

A supervisor that can call N agents in a loop is a supervisor that can burn a
budget on one question. Prompting alone does not prevent it - a smaller model
will cheerfully ask the same agent the same thing eight times - so these rules
are enforced in code, in ADK's `before_tool_callback`, where returning a dict
replaces the tool call with that dict.

Three rules, each earned from watching a real turn misbehave:

  * PLAN FIRST. A delegation before `record_plan` is refused once, with an
    instruction to plan. This is what makes "chalk out a plan" a property of
    the system rather than a hope about the prompt.
  * DO NOT REPEAT YOURSELF. The same request to the same agent returns the
    first answer again, flagged, instead of paying for it twice. This alone
    ends the most common loop.
  * KNOW WHEN TO STOP. Past a budget of delegations the supervisor is told to
    answer with what it has. A capped, honest answer beats an unbounded one.

All state is per-invocation: one user turn, keyed on ADK's invocation id.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

logger = logging.getLogger(__name__)

PLANNING_TOOL = "record_plan"
DISCOVERY_TOOL = "discover_agents"
_INTERNAL_TOOLS = {PLANNING_TOOL, DISCOVERY_TOOL}

# Turns tracked at once. Only guards against unbounded growth in a long-lived
# process; a turn's entry is only needed while that turn runs.
_MAX_TRACKED_TURNS = 256

# How many delegations may be refused for want of a plan before the guard
# gives up and lets them through. A model that issues three calls in parallel
# gets all three refused, plans, and retries - so this allows a couple of
# rounds of that. Without a ceiling, a model that never plans would be blocked
# forever, which is a worse failure than an unplanned answer.
_MAX_PLAN_BLOCKS = 8


@dataclass
class _TurnState:
    planned: bool = False
    plan_reminders: int = 0
    delegations: int = 0
    # (tool name, request text) -> the response we already got back
    answers: dict[tuple[str, str], Any] = field(default_factory=dict)
    # Calls this guard answered itself. `after_tool` still fires for them, and
    # caching a refusal as if the agent had said it would poison the retry:
    # the model's perfectly correct second attempt would get the refusal back.
    suppressed: set[tuple[str, str]] = field(default_factory=set)


def _unwrap(response: Any) -> Any:
    """Pull an agent's answer out of ADK's `{"result": ...}` envelope.

    Stored as-is, the envelope nests when it is handed back as a cached
    answer, and both the model and the trace end up reading
    `{'result': {'result': '...'}}` instead of a sentence.
    """
    if isinstance(response, dict) and set(response) == {"result"}:
        return response["result"]
    return response


def _request_key(args: dict[str, Any]) -> str:
    """Normalise a delegation's arguments into a comparable key."""
    if "request" in args:
        value = args["request"]
    else:
        # AgentTool declares a single `request`, but a model sometimes sends
        # the remote agent's own tool arguments instead. Sorting makes the key
        # stable regardless of the order they arrive in.
        value = repr(sorted((str(k), str(v)) for k, v in args.items()))
    return " ".join(str(value).lower().split())


class DelegationGuard:
    """Enforces plan-first, no-repeats and a delegation budget."""

    def __init__(self, *, max_delegations: int = 12) -> None:
        self._max_delegations = max_delegations
        self._turns: OrderedDict[str, _TurnState] = OrderedDict()

    def _state(self, invocation_id: str) -> _TurnState:
        state = self._turns.get(invocation_id)
        if state is None:
            state = _TurnState()
            self._turns[invocation_id] = state
            while len(self._turns) > _MAX_TRACKED_TURNS:
                self._turns.popitem(last=False)
        self._turns.move_to_end(invocation_id)
        return state

    def before_tool(
        self, tool: BaseTool, args: dict[str, Any], tool_context: ToolContext
    ) -> dict[str, Any] | None:
        """Return a dict to replace the tool call, or None to let it proceed."""
        state = self._state(tool_context.invocation_id)

        if tool.name == PLANNING_TOOL:
            state.planned = True
            return None

        if tool.name in _INTERNAL_TOOLS:
            return None

        key = (tool.name, _request_key(args))

        # --- rule 1: plan before delegating ------------------------------
        if not state.planned:
            state.plan_reminders += 1
            if state.plan_reminders <= _MAX_PLAN_BLOCKS:
                logger.info(
                    "Blocked delegation to %r before a plan was recorded", tool.name
                )
                state.suppressed.add(key)
                return {
                    "status": "blocked",
                    "error_message": (
                        "You have not recorded a plan for this request yet, so "
                        "nothing was sent. Call record_plan with the goal and "
                        "the ordered steps first, then make this call again "
                        "unchanged."
                    ),
                }
            logger.warning(
                "Allowing delegation to %r without a plan after %d refusals",
                tool.name,
                state.plan_reminders,
            )

        # --- rule 2: do not ask the same thing twice ----------------------
        if key in state.answers:
            state.suppressed.add(key)
            logger.info("Short-circuiting repeat delegation to %r", tool.name)
            return {
                "status": "already_answered",
                "result": state.answers[key],
                "error_message": (
                    f"You already sent this exact request to {tool.name} in this "
                    "turn and this was the answer. Do not send it again. Either "
                    "use this answer, ask something materially different, or "
                    "give the user your final answer now."
                ),
            }

        # --- rule 3: stay inside the budget -------------------------------
        if state.delegations >= self._max_delegations:
            logger.warning(
                "Delegation budget of %d reached; refusing call to %r",
                self._max_delegations,
                tool.name,
            )
            state.suppressed.add(key)
            return {
                "status": "budget_exhausted",
                "error_message": (
                    f"You have made {state.delegations} agent calls for this one "
                    "request, which is the limit. Stop delegating and answer the "
                    "user now using what you already have. Say plainly which part "
                    "of the question you could not resolve."
                ),
            }

        state.delegations += 1
        return None

    def after_tool(
        self,
        tool: BaseTool,
        args: dict[str, Any],
        tool_context: ToolContext,
        tool_response: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Remember each delegation's answer so a repeat can be short-circuited."""
        if tool.name in _INTERNAL_TOOLS:
            return None
        state = self._state(tool_context.invocation_id)
        key = (tool.name, _request_key(args))
        if key in state.suppressed:
            # This response is the guard's own, not the agent's. Forget the
            # mark so a genuine retry of the same request is cached normally.
            state.suppressed.discard(key)
            return None
        state.answers.setdefault(key, _unwrap(tool_response))
        return None

    def forget(self, invocation_id: str) -> None:
        self._turns.pop(invocation_id, None)
