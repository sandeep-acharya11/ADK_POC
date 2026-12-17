from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from a2a.client.client import SendMessageRequest
from a2a.types import Message, Part, StreamResponse
from starlette.applications import Starlette

from agentkit.config import AgentSettings
from agentkit.server import build_app
from app.drift import (
    DriftConfigurationError,
    _relative_card_path,
    _score_case,
    _validate_profile,
    evaluate_agent,
    evaluation_cases,
)
from app.registry import AgentRegistry, RegisteredAgent

_ROLE_AGENT = Message.DESCRIPTOR.fields_by_name["role"].enum_type.values_by_name[
    "ROLE_AGENT"
].number


def _agent(
    tool_name: str = "external_agent",
    base_url: str = "http://agent.example",
    card_url: str | None = None,
    **kwargs: object,
) -> RegisteredAgent:
    return RegisteredAgent(
        tool_name=tool_name,
        card_name="External Agent",
        base_url=base_url,
        card_url=card_url or f"{base_url}/.well-known/agent-card.json",
        **kwargs,
    )


class DriftProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_external_profile_is_loaded_from_well_known_url(self) -> None:
        profile = {
            "cases": [
                {
                    "id": "hello",
                    "request": "Say hello",
                    "expected_contains": ["hello"],
                }
            ]
        }
        response = Mock()
        response.json.return_value = profile
        client = AsyncMock()
        client.get.return_value = response
        context = AsyncMock()
        context.__aenter__.return_value = client

        with patch("app.drift.httpx.AsyncClient", return_value=context):
            cases = await evaluation_cases(_agent())

        self.assertEqual(cases[0]["id"], "hello")
        client.get.assert_awaited_once_with(
            "http://agent.example/.well-known/drift-evaluation.json"
        )

    async def test_missing_external_profile_is_rejected(self) -> None:
        url = "http://agent.example/.well-known/drift-evaluation.json"
        request = httpx.Request("GET", url)
        response = httpx.Response(404, request=request)
        client = AsyncMock()
        client.get.return_value = response
        context = AsyncMock()
        context.__aenter__.return_value = client

        with patch("app.drift.httpx.AsyncClient", return_value=context):
            with self.assertRaisesRegex(DriftConfigurationError, "No drift profile found"):
                await evaluation_cases(_agent(tool_name="unknown_agent"))

    def test_duplicate_case_ids_are_rejected(self) -> None:
        with self.assertRaises(DriftConfigurationError):
            _validate_profile(
                {
                    "cases": [
                        {
                            "id": "same",
                            "request": "First",
                            "expected_contains": ["first"],
                        },
                        {
                            "id": "same",
                            "request": "Second",
                            "expected_contains": ["second"],
                        },
                    ]
                }
            )

    def test_each_sample_and_template_has_a_valid_local_profile(self) -> None:
        agents_dir = Path(__file__).parents[1] / "agents"
        for directory in ("time_agent", "currency_agent", "travel_agent", "_template"):
            profile_path = agents_dir / directory / "drift-evaluation.json"
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertTrue(_validate_profile(profile), directory)

    def test_custom_card_path_is_relative_to_agent_base_path(self) -> None:
        agent = _agent(
            base_url="https://agent.example/a2a",
            card_url="https://agent.example/a2a/cards/current.json",
        )

        self.assertEqual(_relative_card_path(agent), "cards/current.json")

    def test_score_requires_all_required_checks_and_one_alternative(self) -> None:
        case = {
            "id": "case",
            "expected_contains": ["time", "UTC"],
            "expected_any_of": ["13:00", "1 PM"],
        }

        result = _score_case(case, "The time is 13:00 UTC.")

        self.assertTrue(result["passed"])
        self.assertEqual(
            _score_case(case, "It is 13:00 UTC.")["failed_checks"],
            ["time"],
        )


class AgentProfileEndpointTests(unittest.TestCase):
    def test_agentkit_serves_the_configured_profile(self) -> None:
        profile_path = (
            Path(__file__).parents[1]
            / "agents"
            / "time_agent"
            / "drift-evaluation.json"
        )
        with patch("agentkit.server.to_a2a", return_value=Starlette()):
            app = build_app(
                SimpleNamespace(name="time_agent"),
                AgentSettings(drift_evaluation_file=str(profile_path)),
            )

        route = next(
            route
            for route in app.routes
            if route.path == "/.well-known/drift-evaluation.json"
        )
        response = asyncio.run(route.endpoint(None))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.body)["cases"][0]["id"], "utc-to-kolkata")


class DriftEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def test_latest_evaluation_survives_registry_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            state_path = str(Path(directory) / "registry.json")
            registry = AgentRegistry(state_file=state_path)
            with patch.object(
                registry,
                "_fetch_card",
                AsyncMock(return_value={"name": "External Agent"}),
            ):
                agent = await registry.register("http://agent.example")
            evaluation = {"drift_scale": 25.0, "pass_rate": 75.0}

            self.assertTrue(
                await registry.record_drift_evaluation(agent.tool_name, evaluation)
            )
            with patch.object(
                registry,
                "_fetch_card",
                AsyncMock(return_value={"name": "External Agent"}),
            ):
                refreshed_agent = await registry.register("http://agent.example")
            self.assertEqual(refreshed_agent.drift_evaluation, evaluation)

            restored = AgentRegistry(state_file=state_path)
            restored.load_from_disk()

            restored_agent = restored.get(agent.tool_name)
            self.assertIsNotNone(restored_agent)
            self.assertEqual(
                restored_agent.drift_evaluation,
                evaluation,
            )

    async def test_evaluate_agent_sends_a2a_prompt_and_scores_response(self) -> None:
        agent = _agent()

        class FakeClient:
            def __init__(self) -> None:
                self.request: SendMessageRequest | None = None

            async def send_message(self, request: SendMessageRequest):
                self.request = request
                yield StreamResponse(
                    message=Message(
                        role=_ROLE_AGENT,
                        parts=[Part(text="Hello there.")],
                    )
                )

            async def close(self) -> None:
                return None

        fake_client = FakeClient()
        factory = type(
            "FakeFactory",
            (),
            {"create_from_url": AsyncMock(return_value=fake_client)},
        )()
        response = Mock()
        response.json.return_value = {
            "cases": [
                {
                    "id": "hello",
                    "request": "Say hello",
                    "expected_contains": ["hello"],
                }
            ]
        }
        http_client = AsyncMock()
        http_client.get.return_value = response
        context = AsyncMock()
        context.__aenter__.return_value = http_client
        with (
            patch("app.drift.httpx.AsyncClient", return_value=context),
            patch("app.drift.ClientFactory", return_value=factory),
        ):
            result = await evaluate_agent(agent)

        self.assertEqual(result["drift_scale"], 0.0)
        self.assertEqual(result["pass_rate"], 100.0)
        request = fake_client.request
        self.assertIsNotNone(request)
        self.assertEqual(request.message.parts[0].text, "Say hello")
        self.assertFalse(request.configuration.return_immediately)
        factory.create_from_url.assert_awaited_once_with(
            "http://agent.example",
            relative_card_path=".well-known/agent-card.json",
        )


if __name__ == "__main__":
    unittest.main()
