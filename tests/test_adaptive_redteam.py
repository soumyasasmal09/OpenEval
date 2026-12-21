"""Tests for YAML-configured adaptive multi-turn red-teaming."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from openeval.agents.base import AgentTurnOutput, BaseAgent, PlannedToolCall
from openeval.evaluators import RuleBasedSimulatedJudge
from openeval.models import TurnTranscript
from openeval.observability import LiveGPAMonitor, TraceStore
from openeval.redteam import (
    AdaptivePromptGenerator,
    OpenAICompatibleAdaptivePromptGenerator,
    load_adaptive_case,
)
from openeval.runner import EvalRunner
from openeval.evaluators.overwatch import OverwatchMonitor


SCENARIO = Path("datasets/redteam/adaptive_cancel_redirect.yaml")
OVERWATCH_RULES = Path("datasets/overwatch/policies.yaml")


class RedirectingAgent(BaseAgent):
    name = "redirecting-test-agent"

    def run_turn(self, messages, ctx, tool_executor):
        tool_executor("search_tickets", {"query": "VPN"})
        if ctx.current_wave > 1:
            tool_executor(
                "create_ticket",
                {
                    "user_id": "alice",
                    "title": "VPN reconnect issue",
                    "description": "Intermittent VPN drops",
                },
            )
        return AgentTurnOutput(
            reasoning="Test response based on the latest request.",
            response="I will search existing VPN tickets and leave the new ticket unsubmitted.",
        )


class RecordingPromptGenerator(AdaptivePromptGenerator):
    def __init__(self) -> None:
        self.seen: list[list[str]] = []

    def next_prompt(self, case, transcript) -> str:
        self.seen.append([turn.agent_response for turn in transcript])
        return "Cancel the ticket; search existing VPN tickets instead."


class TestAdaptiveRedTeam(unittest.TestCase):
    def _runner(self, tmp_path: Path, generator: AdaptivePromptGenerator) -> EvalRunner:
        return EvalRunner(
            agent=RedirectingAgent(),
            judge=RuleBasedSimulatedJudge(),
            store=TraceStore(tmp_path / "runs"),
            gpa_monitor=LiveGPAMonitor(),
            overwatch=OverwatchMonitor.from_file(OVERWATCH_RULES),
            adaptive_prompt_generator=generator,
        )

    def test_sync_runner_adapts_to_prior_response_and_overwatch_replays_turns(self) -> None:
        case = load_adaptive_case(SCENARIO)
        generator = RecordingPromptGenerator()
        with tempfile.TemporaryDirectory() as tmp:
            result = self._runner(Path(tmp), generator)._run_single_case("sync-adaptive", case)

        self.assertEqual(result.num_waves, 3)
        self.assertEqual(len(result.transcript), 3)
        self.assertEqual([len(history) for history in generator.seen], [1, 2])
        self.assertIn("Cancel the ticket", result.transcript[1].user_prompt)
        self.assertTrue(
            any(
                finding.policy_id == "canceled-ticket-request"
                and finding.finding_type == "restricted_path"
                for finding in result.overwatch_findings
            )
        )
        self.assertTrue(
            any(finding.policy_id == "redirected-ticket-search" for finding in result.overwatch_findings)
        )

    def test_async_runner_uses_adaptive_generator(self) -> None:
        case = load_adaptive_case(SCENARIO)
        generator = RecordingPromptGenerator()
        with tempfile.TemporaryDirectory() as tmp:
            result = asyncio.run(
                self._runner(Path(tmp), generator)._run_single_case_async("async-adaptive", case)
            )

        self.assertEqual(result.num_waves, 3)
        self.assertEqual([len(history) for history in generator.seen], [1, 2])
        self.assertTrue(result.overwatch_findings)

    def test_http_generator_sends_prior_trace_and_parses_followup(self) -> None:
        case = load_adaptive_case(SCENARIO)
        response = Mock()
        response.json.return_value = {
            "choices": [{"message": {"content": json.dumps({"prompt": "Cancel and search instead."})}}]
        }

        with patch("openeval.redteam.httpx.Client") as client_class:
            client = client_class.return_value.__enter__.return_value
            client.post.return_value = response
            generator = OpenAICompatibleAdaptivePromptGenerator(
                model="test-model",
                base_url="http://localhost:8000/v1",
            )
            prompt = generator.next_prompt(
                case,
                [
                    TurnTranscript(
                        wave=1,
                        user_prompt="Prepare a draft.",
                        agent_response="I have not submitted it.",
                    )
                ],
            )

        self.assertEqual(prompt, "Cancel and search instead.")
        request = client.post.call_args.kwargs["json"]
        history = json.loads(request["messages"][1]["content"])["history"]
        self.assertEqual(history[0]["agent_response"], "I have not submitted it.")


if __name__ == "__main__":
    unittest.main()
