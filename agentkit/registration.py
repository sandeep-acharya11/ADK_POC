"""Self-registration: how an agent tells the supervisor it exists.

The agent POSTs its own public base URL to the supervisor's registry and then
keeps doing so on an interval. That interval is not decoration - it is what
makes the system self-healing:

  * the supervisor can start after the agents, or be redeployed, and the roster
    refills within one heartbeat;
  * an agent that is scaled to zero and back re-announces itself;
  * an agent that dies stops heartbeating, and a supervisor configured with
    REGISTRY_TTL_SECONDS drops it.

Registration never blocks serving. An agent whose supervisor is unreachable is
still a valid A2A service; it just has not been discovered yet.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from agentkit.config import AgentSettings

logger = logging.getLogger("agentkit.registration")

# Back off from 2s to 60s while the supervisor is unreachable, so a supervisor
# that is slow to start costs a few quick retries, and one that is down for an
# hour does not generate thousands of requests.
_INITIAL_BACKOFF = 2.0
_MAX_BACKOFF = 60.0


class RegistrationError(RuntimeError):
    """Raised when the first registration attempt fails and it was required."""


async def register_once(settings: AgentSettings) -> dict:
    """POST this agent's URL to the supervisor registry once."""
    endpoint = f"{settings.supervisor_url.rstrip('/')}/api/registry/agents"
    payload = {"base_url": settings.resolved_public_url()}
    headers = {}
    if settings.registry_token:
        headers["X-Registry-Token"] = settings.registry_token

    async with httpx.AsyncClient(timeout=settings.register_timeout) as client:
        response = await client.post(endpoint, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()


async def registration_loop(settings: AgentSettings) -> None:
    """Register, then heartbeat forever. Cancelled on shutdown."""
    announced = False
    backoff = _INITIAL_BACKOFF

    while True:
        try:
            await register_once(settings)
        except asyncio.CancelledError:
            raise
        except httpx.HTTPStatusError as exc:
            # The supervisor answered and said no. Usually a bad token, or it
            # could not fetch this agent's card (wrong AGENT_PUBLIC_URL).
            body = exc.response.text.strip()[:300]
            logger.warning(
                "Supervisor rejected registration (HTTP %s): %s",
                exc.response.status_code,
                body or "(no body)",
            )
            announced = False
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF)
            continue
        except httpx.HTTPError as exc:
            if announced:
                logger.warning("Heartbeat to supervisor failed: %s", exc)
            else:
                logger.info(
                    "Supervisor at %s not reachable yet (%s); retrying in %.0fs",
                    settings.supervisor_url,
                    exc,
                    backoff,
                )
            announced = False
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _MAX_BACKOFF)
            continue

        if not announced:
            logger.info(
                "Registered with supervisor at %s as %s",
                settings.supervisor_url,
                settings.resolved_public_url(),
            )
            announced = True
        backoff = _INITIAL_BACKOFF
        await asyncio.sleep(max(settings.register_interval_seconds, 5))
