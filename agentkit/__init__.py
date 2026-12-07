"""agentkit - everything an onboarded agent needs, so it needs nothing else.

Writing an agent for this system is one file:

    from google.adk.agents import Agent
    from agentkit import build_model, serve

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

    if __name__ == "__main__":
        serve(root_agent)

`serve` exposes the agent over A2A, publishes its agent card, adds /healthz and
/readyz, and registers the agent with the supervisor named in SUPERVISOR_URL.
"""

from agentkit.config import AgentSettings, settings
from agentkit.server import build_app, build_model, serve

__all__ = ["AgentSettings", "build_app", "build_model", "serve", "settings"]
