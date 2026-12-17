"""Generic entry point: `python -m agentkit`.

Imports the module named by AGENT_MODULE, finds its `root_agent`, serves it.
This is what lets every onboarded agent share one Dockerfile - the image needs
no per-agent command, only the agent's own code on the path.
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import replace
from pathlib import Path

from google.adk.agents import BaseAgent

from agentkit.config import AgentSettings
from agentkit.server import serve

DEFAULT_AGENT_MODULE = "agent.agent"


def main() -> int:
    module_name = os.environ.get("AGENT_MODULE", DEFAULT_AGENT_MODULE).strip()
    attr_name = os.environ.get("AGENT_ATTR", "root_agent").strip()

    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        print(
            f"agentkit: could not import AGENT_MODULE={module_name!r}: {exc}",
            file=sys.stderr,
        )
        return 2

    agent = getattr(module, attr_name, None)
    if agent is None:
        print(
            f"agentkit: {module_name} has no attribute {attr_name!r}. "
            "An agent module must define `root_agent`.",
            file=sys.stderr,
        )
        return 2
    if not isinstance(agent, BaseAgent):
        print(
            f"agentkit: {module_name}.{attr_name} is a "
            f"{type(agent).__name__}, not an ADK agent.",
            file=sys.stderr,
        )
        return 2

    agent_settings = getattr(module, "settings", None)
    if agent_settings is not None:
        if not isinstance(agent_settings, AgentSettings):
            print(
                f"agentkit: {module_name}.settings must be an AgentSettings "
                f"instance, not {type(agent_settings).__name__}.",
                file=sys.stderr,
            )
            return 2

        module_path = getattr(module, "__file__", None)
        if module_path:
            module_dir = Path(module_path).resolve().parent
            relative_paths: dict[str, str] = {}
            for setting_name in ("agent_card", "drift_evaluation_file"):
                configured_path = getattr(agent_settings, setting_name)
                if configured_path and not Path(configured_path).is_absolute():
                    relative_paths[setting_name] = str(module_dir / configured_path)
            if relative_paths:
                agent_settings = replace(agent_settings, **relative_paths)

    serve(agent, agent_settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
