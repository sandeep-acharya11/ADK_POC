"""The supervisor agent package.

`root_agent` is the name ADK's own tooling (`adk web`, `adk run`) looks for
when it imports an agent package.
"""

from app.runtime import registry
from app.supervisor_agent.agent import PLAN_STATE_KEY, build_supervisor

root_agent = build_supervisor(registry)

__all__ = ["PLAN_STATE_KEY", "build_supervisor", "registry", "root_agent"]
