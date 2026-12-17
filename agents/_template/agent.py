"""__AGENT_TITLE__ - one line on what this agent is for.

Edit this file and drift-evaluation.json. `agentkit` turns `root_agent` below
into a containerised A2A service that registers itself with the supervisor and
serves its behavioral evaluation profile.

Three things decide whether the supervisor uses your agent well, and all three
are read by a language model, not by a human:

  1. `description` - published on your A2A card. This is how the supervisor
     decides whether a request belongs to you. Name the capability and, just as
     usefully, name what you do NOT do.
  2. Each tool's docstring and type hints - ADK turns them into the tool schema
     your own model sees. Write them as instructions, not as notes.
  3. `instruction` - how you behave once a request arrives.

Run it with everything else:   .\\scripts\\run_local.ps1
Build and ship it:             .\\scripts\\build_agent.ps1 -Name __AGENT_DIR__
                               .\\scripts\\deploy_agent.ps1 -Name __AGENT_DIR__

See agents/README.md for the profile format and onboarding contract.
"""

from __future__ import annotations

from pathlib import Path

from google.adk.agents import Agent

from agentkit import AgentSettings, build_model, serve


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
# A plain Python function is a tool. Return a dict with a "status" key so the
# model can tell success from failure, and put a human-readable reason in
# "error_message" when something goes wrong - the supervisor relays that
# reason to the user.


def example_tool(subject: str, detail: str = "") -> dict:
    """Replace this with what your agent actually does.

    Args:
        subject: What to act on. Describe it precisely; this text is the only
            thing the model has to decide what to pass.
        detail: Optional extra context. Defaults to empty.

    Returns:
        A dict with "status" ("ok" or "error"). On success it also has
        "result". On error it has "error_message".
    """
    if not subject.strip():
        return {"status": "error", "error_message": "subject must not be empty."}

    return {
        "status": "ok",
        "result": f"__AGENT_DIR__ handled {subject!r}"
        + (f" with detail {detail!r}" if detail else ""),
    }


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------

root_agent = Agent(
    # Must be a valid identifier. The supervisor calls you by this name, and
    # users see it in the plan, so make it describe the capability.
    name="__AGENT_NAME__",
    model=build_model(),
    description=(
        "TODO: one or two sentences naming the capability you provide, in the "
        "words a user would use. Say what you do not cover too - that is what "
        "stops the supervisor routing the wrong work to you."
    ),
    instruction=(
        "TODO: how you behave. Say what you answer, that you should call your "
        "tools rather than answer from memory, how long an answer should be, "
        "and what to do with a request outside your scope.\n"
        "You get no conversation history: every request from the supervisor "
        "stands alone, so never refer to 'the previous question'."
    ),
    tools=[example_tool],
)

settings = AgentSettings(
    drift_evaluation_file=str(
        Path(__file__).resolve().with_name("drift-evaluation.json")
    )
)

if __name__ == "__main__":
    serve(root_agent, settings)
