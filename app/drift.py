"""Deterministic behavioral regression checks for registered A2A agents."""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import aclosing
from datetime import datetime, timezone
from typing import Any

import httpx
from a2a.client.base_client import Client
from a2a.client.client import ClientConfig, SendMessageRequest
from a2a.client.client_factory import ClientFactory
from a2a.client.errors import A2AClientError
from a2a.types import Message, Part, SendMessageConfiguration

from app.config import settings
from app.registry import RegisteredAgent

logger = logging.getLogger(__name__)

_MAX_CASES = 25
_MAX_REQUEST_LENGTH = 4000
_ROLE_USER = Message.DESCRIPTOR.fields_by_name["role"].enum_type.values_by_name[
    "ROLE_USER"
].number
_ROLE_AGENT = Message.DESCRIPTOR.fields_by_name["role"].enum_type.values_by_name[
    "ROLE_AGENT"
].number


class DriftConfigurationError(ValueError):
    """Raised when an agent has no valid behavioral evaluation profile."""


class DriftEvaluationError(RuntimeError):
    """Raised when an agent cannot complete a behavioral evaluation."""


def _validate_profile(profile: Any) -> list[dict[str, Any]]:
    if not isinstance(profile, dict):
        raise DriftConfigurationError("The drift evaluation profile must be an object.")

    cases = profile.get("cases")
    if not isinstance(cases, list) or not cases:
        raise DriftConfigurationError("The drift evaluation profile has no cases.")
    if len(cases) > _MAX_CASES:
        raise DriftConfigurationError(
            f"The drift evaluation profile cannot exceed {_MAX_CASES} cases."
        )

    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            raise DriftConfigurationError(f"Case {index} must be an object.")
        case_id = case.get("id")
        request = case.get("request")
        required = case.get("expected_contains", [])
        alternatives = case.get("expected_any_of", [])
        if not isinstance(case_id, str) or not case_id.strip():
            raise DriftConfigurationError(f"Case {index} needs a non-empty id.")
        if case_id.strip() in seen_ids:
            raise DriftConfigurationError(f"Case id {case_id!r} is duplicated.")
        seen_ids.add(case_id.strip())
        if not isinstance(request, str) or not request.strip():
            raise DriftConfigurationError(f"Case {case_id!r} needs a request.")
        if len(request) > _MAX_REQUEST_LENGTH:
            raise DriftConfigurationError(
                f"Case {case_id!r} exceeds {_MAX_REQUEST_LENGTH} characters."
            )
        if not isinstance(required, list) or not all(
            isinstance(value, str) and value.strip() for value in required
        ):
            raise DriftConfigurationError(
                f"Case {case_id!r} expected_contains must be a list of strings."
            )
        if not isinstance(alternatives, list) or not all(
            isinstance(value, str) and value.strip() for value in alternatives
        ):
            raise DriftConfigurationError(
                f"Case {case_id!r} expected_any_of must be a list of strings."
            )
        if not required and not alternatives:
            raise DriftConfigurationError(
                f"Case {case_id!r} needs expected_contains or expected_any_of."
            )
        validated.append(
            {
                "id": case_id.strip(),
                "request": request.strip(),
                "expected_contains": required,
                "expected_any_of": alternatives,
            }
        )
    return validated


async def evaluation_cases(agent: RegisteredAgent) -> list[dict[str, Any]]:
    """Fetch and validate the profile exposed by the agent."""
    profile_url = f"{agent.base_url}/.well-known/drift-evaluation.json"
    try:
        async with httpx.AsyncClient(
            timeout=settings.registry_fetch_timeout,
            follow_redirects=True,
        ) as client:
            response = await client.get(profile_url)
            response.raise_for_status()
            profile = response.json()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise DriftConfigurationError(
                f"No drift profile found at {profile_url}."
            ) from exc
        raise DriftEvaluationError(
            f"Could not load the drift profile: HTTP {exc.response.status_code}."
        ) from exc
    except httpx.HTTPError as exc:
        raise DriftEvaluationError(
            f"Could not reach the drift profile at {profile_url}: {exc}"
        ) from exc
    except ValueError as exc:
        raise DriftConfigurationError(
            f"The drift profile at {profile_url} is not valid JSON."
        ) from exc
    return _validate_profile(profile)


def _score_case(case: dict[str, Any], response: str) -> dict[str, Any]:
    normalized = response.casefold()
    matched = [
        check
        for check in case["expected_contains"]
        if check.casefold() in normalized
    ]
    failed = [
        check
        for check in case["expected_contains"]
        if check.casefold() not in normalized
    ]
    alternatives = case["expected_any_of"]
    if alternatives and not any(
        option.casefold() in normalized for option in alternatives
    ):
        failed.append("one of: " + " | ".join(alternatives))
    elif alternatives:
        matched.append("one alternative")
    return {
        "id": case["id"],
        "passed": not failed,
        "matched_checks": matched,
        "failed_checks": failed,
    }


def _response_text(response: Any) -> str:
    parts: list[str] = []
    if response.HasField("message"):
        parts.extend(
            part.text
            for part in response.message.parts
            if part.text
        )
    if response.HasField("task"):
        for artifact in response.task.artifacts:
            parts.extend(part.text for part in artifact.parts if part.text)
        for message in response.task.history:
            if message.role == _ROLE_AGENT:
                parts.extend(part.text for part in message.parts if part.text)
    return "\n".join(parts)


def _relative_card_path(agent: RegisteredAgent) -> str:
    base_path = httpx.URL(agent.base_url).path.rstrip("/")
    card_path = httpx.URL(agent.card_url).path
    if base_path and card_path.startswith(base_path + "/"):
        return card_path[len(base_path) + 1 :]
    return card_path.lstrip("/")


async def _send_case(client: Client, request_text: str) -> str:
    request = SendMessageRequest(
        message=Message(
            message_id=str(uuid.uuid4()),
            context_id=str(uuid.uuid4()),
            role=_ROLE_USER,
            parts=[Part(text=request_text)],
        ),
        configuration=SendMessageConfiguration(
            accepted_output_modes=["text/plain"],
        ),
    )
    responses: list[str] = []
    async with aclosing(client.send_message(request)) as events:
        async for event in events:
            text = _response_text(event)
            if text:
                responses.append(text)
    if not responses:
        raise DriftEvaluationError("The agent returned no text for an evaluation case.")
    return responses[-1]


async def evaluate_agent(agent: RegisteredAgent) -> dict[str, Any]:
    cases = await evaluation_cases(agent)
    async with httpx.AsyncClient(
        timeout=settings.a2a_timeout_seconds
    ) as http_client:
        try:
            client = await ClientFactory(
                ClientConfig(
                    streaming=False,
                    httpx_client=http_client,
                )
            ).create_from_url(
                agent.base_url,
                relative_card_path=_relative_card_path(agent),
            )
        except (A2AClientError, ValueError, httpx.HTTPError) as exc:
            raise DriftEvaluationError(
                f"Could not create an A2A client for this agent: {exc}"
            ) from exc

        results: list[dict[str, Any]] = []
        try:
            for case in cases:
                try:
                    response = await asyncio.wait_for(
                        _send_case(client, case["request"]),
                        timeout=settings.a2a_timeout_seconds,
                    )
                except (
                    A2AClientError,
                    asyncio.TimeoutError,
                    OSError,
                    httpx.HTTPError,
                ) as exc:
                    raise DriftEvaluationError(
                        f"Evaluation case {case['id']!r} failed to call the agent: {exc}"
                    ) from exc
                results.append(_score_case(case, response))
        finally:
            await client.close()

    passed = sum(result["passed"] for result in results)
    pass_rate = round(100 * passed / len(results), 1)
    failed_cases = [result["id"] for result in results if not result["passed"]]
    logger.info(
        "Drift evaluation for %r: %d/%d cases passed",
        agent.tool_name,
        passed,
        len(results),
    )
    return {
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline_pass_rate": 100.0,
        "pass_rate": pass_rate,
        "drift_scale": round(100.0 - pass_rate, 1),
        "passed_cases": passed,
        "total_cases": len(results),
        "failed_cases": failed_cases,
        "cases": results,
    }
