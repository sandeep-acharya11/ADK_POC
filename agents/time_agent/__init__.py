"""Makes this folder an importable package.

A relative import keeps working after the shared Dockerfile copies the folder
in as `agent/`, which is what lets one image command serve any agent.
"""

from .agent import root_agent

__all__ = ["root_agent"]
