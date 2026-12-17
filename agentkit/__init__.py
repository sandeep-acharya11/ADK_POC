"""agentkit - the shared runtime for onboarded agents.

An agent defines its behavior and evaluation profile:

    from google.adk.agents import Agent
    from pathlib import Path
    from agentkit import AgentSettings, build_model, serve

    def my_tool(x: str) -> dict:
        \"\"\"What this does, written for the model to read.\"\"\"
        return {"status": "ok", "result": x.upper()}

    root_agent = Agent(
        name="shouty_agent",
        model=build_model(),
        description="Shouts things. The supervisor routes on this sentence.",
        instruction="Shout whatever you are given, using the shout tool.",
        tools=[my_tool],
    )

    settings = AgentSettings(
        drift_evaluation_file=str(
            Path(__file__).with_name("drift-evaluation.json")
        )
    )

    if __name__ == "__main__":
        serve(root_agent, settings)

`serve` exposes the agent over A2A, publishes its agent card, adds /healthz and
/readyz, publishes the configured drift profile, and registers with the
supervisor named in SUPERVISOR_URL.
"""

from agentkit.config import AgentSettings, settings
from agentkit.server import build_app, build_model, serve

__all__ = ["AgentSettings", "build_app", "build_model", "serve", "settings"]
