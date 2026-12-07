"""Process-wide singletons.

The registry and the supervisor must be the same objects whether the process
was started by `python -m app.main` (FastAPI) or by `adk web` (which imports
`app.supervisor_agent` and looks for `root_agent`). Keeping them here, rather
than in either entry point, is what guarantees that.
"""

from __future__ import annotations

import logging

from app.config import settings
from app.registry import AgentRegistry

logger = logging.getLogger(__name__)

registry = AgentRegistry(
    fetch_timeout=settings.registry_fetch_timeout,
    refresh_seconds=settings.registry_refresh_seconds,
    ttl_seconds=settings.registry_ttl_seconds,
    state_file=settings.registry_state_file,
)

_started = False


async def start_registry() -> None:
    """Load persisted agents, seed the configured ones, start the refresher.

    Safe to call more than once; only the first call does the work.
    """
    global _started
    if _started:
        return
    _started = True

    registry.load_from_disk()

    seeds = settings.seed_urls()
    if seeds:
        logger.info("Seeding registry with %d configured agent URL(s)", len(seeds))
        await registry.seed(seeds)

    await registry.start_refresh_loop()
    logger.info(
        "Registry ready: %d agent(s), %d live",
        len(registry.all_agents()),
        len(registry.live_agents()),
    )


async def stop_registry() -> None:
    global _started
    await registry.aclose()
    _started = False
