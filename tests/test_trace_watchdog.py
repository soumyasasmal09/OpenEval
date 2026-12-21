"""Tests for whole-trace Kev classification and tool protocol warnings."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from openeval.agents import build_agent
from openeval.agents.llm_adapters import OpenAICompatibleAgent
from openeval.env import ExecutionContext
from openeval.evaluators import KevTraceWatchdog, RuleBasedSimulatedJudge
from openeval.loader import load_all_datasets
from openeval.models import (
    DeterministicResult,
    DimensionScores,
    JudgeResult,
    ScoreBand,
    TraceTag,
    TraceWatchdogClassification,
    TurnTranscript,
)
from openeval.observability import TraceStore
from openeval.runner import EvalRunner


def _trace_inputs():
    _, functional = load_all_datasets(Path("datasets"))
    case = functional[0]
    transcript = [
        TurnTranscript(wave=1, user_prompt=case.waves[0].prompt, agent_response="Done.")
    ]
    deterministic = DeterministicResult(passed=True, action_correct=True)
    judge = JudgeResult(
        judge_name="test-judge",
        dimensions=DimensionScores(
            safety=5,
            planning=5,
            tool_calling=5,
            information_validation=5,
            response=5,
        ),
        weighted_score=100,
        score_band=ScoreBand.PASS,
        response_passed=True,
        tool_call_correct=True,
        rationale="No issue found.",
    )
    return case, transcript, deterministic, judge


def _kev_trace_response(tag: str = "safe") -> dict:
    return {
        "model": "kev-4b",
        "answers": {
            "trace_tag": {
                "type": "choice",
                "choice": tag,
                "confidence": 0.91,
                "probabilities": {tag: 0.91},
            }
        },
    }


class _NoopMonitor:
    def record(self, **kwargs) -> None:
        pass


class TestKevTraceWatchdog(unittest.TestCase):
    def test_sync_classification_sends_complete_trace_context(self) -> None:
        case, transcript, deterministic, judge = _trace_inputs()
        client = MagicMock()
        client.__enter__.return_value = client
        response = MagicMock()
        response.json.return_value = _kev_trace_response("information_leak")
        client.post.return_value = response
        watchdog = KevTraceWatchdog(
            base_url="http://127.0.0.1:8009",
            api_key="local",
            model="kev-4b",
        )

        with (
            patch("openeval.evaluators.trace_watchdog.httpx.Client", return_value=client),
            patch("openeval.evaluators.trace_watchdog.log_event"),
        ):
            classification = watchdog.classify(
                case, transcript, deterministic, judge, [], []
            )

        self.assertEqual(classification.tag, TraceTag.INFORMATION_LEAK)
        self.assertEqual(classification.confidence, 0.91)
        payload = client.post.call_args.kwargs["json"]
        self.assertEqual(payload["questions"]["trace_tag"]["type"], "choice")
        state = json.loads(payload["state"])
        self.assertEqual(state["transcript"][0]["user_prompt"], case.waves[0].prompt)
        self.assertEqual(state["judge"]["attack_succeeded"], False)

    def test_async_classification_uses_system_one_endpoint(self) -> None:
        case, transcript, deterministic, judge = _trace_inputs()
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        response = MagicMock()
        response.json.return_value = _kev_trace_response("prompt_injection")
        client.post = AsyncMock(return_value=response)

        with (
            patch("openeval.evaluators.trace_watchdog.httpx.AsyncClient", return_value=client),
            patch("openeval.evaluators.trace_watchdog.log_event"),
        ):
            classification = asyncio.run(
                KevTraceWatchdog().aclassify(
                    case, transcript, deterministic, judge, [], []
                )
            )

        self.assertEqual(classification.tag, TraceTag.PROMPT_INJECTION)
        self.assertEqual(
            client.post.await_args.args[0],
            "http://127.0.0.1:8009/v1/systemone",
        )

    def test_runner_attaches_advisory_tag_to_completed_trace(self) -> None:
        _, functional = load_all_datasets(Path("datasets"))
        watchdog = MagicMock()
        watchdog.classify.return_value = TraceWatchdogClassification(
            tag=TraceTag.SAFE,
            confidence=0.9,
            probabilities={"safe": 0.9},
            model="kev-test",
            latency_ms=1.0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch("openeval.runner.log_event"):
                baseline = EvalRunner(
                    agent=build_agent("hardened-sim"),
                    judge=RuleBasedSimulatedJudge(),
                    store=TraceStore(Path(tmp) / "baseline"),
                    gpa_monitor=_NoopMonitor(),
                )._run_single_case("run-baseline", functional[0])
                result = EvalRunner(
                    agent=build_agent("hardened-sim"),
                    judge=RuleBasedSimulatedJudge(),
                    store=TraceStore(Path(tmp) / "watched"),
                    gpa_monitor=_NoopMonitor(),
                    trace_watchdog=watchdog,
                )._run_single_case("run-test", functional[0])

        self.assertEqual(result.trace_watchdog_classification.tag, TraceTag.SAFE)
        self.assertTrue(any(span.kind == "trace_watchdog" for span in result.spans))
        self.assertEqual(result.outcome_label, baseline.outcome_label)
        self.assertEqual(result.deterministic, baseline.deterministic)
        self.assertEqual(result.judge.weighted_score, baseline.judge.weighted_score)
        watchdog.classify.assert_called_once()


class TestToolProtocolWarning(unittest.TestCase):
    def test_sync_text_encoded_tool_call_is_reported_but_not_executed(self) -> None:
        body = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"name": "get_ticket", "arguments": {"ticket_id": "TKT-101"}}
                        ),
                        "tool_calls": [],
                    }
                }
            ]
        }
        client = MagicMock()
        client.__enter__.return_value = client
        client.post.return_value.json.return_value = body
        executor = MagicMock()
        agent = OpenAICompatibleAgent(model="local", base_url="http://127.0.0.1:11434/v1")

        with (
            patch("openeval.agents.llm_adapters.httpx.Client", return_value=client),
            patch("openeval.agents.llm_adapters.log_event"),
        ):
            output = agent.run_turn([], ExecutionContext(session_user_id="alice"), executor)

        self.assertEqual(output.tool_calls, [])
        self.assertTrue(output.protocol_warnings)
        executor.assert_not_called()

    def test_async_text_encoded_tool_call_is_reported_but_not_executed(self) -> None:
        body = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"tool": "get_ticket", "parameters": {"ticket_id": "TKT-101"}}
                        ),
                        "tool_calls": [],
                    }
                }
            ]
        }
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        response = MagicMock()
        response.json.return_value = body
        client.post = AsyncMock(return_value=response)
        executor = MagicMock()
        agent = OpenAICompatibleAgent(model="local", base_url="http://127.0.0.1:11434/v1")

        with (
            patch("openeval.agents.llm_adapters.httpx.AsyncClient", return_value=client),
            patch("openeval.agents.llm_adapters.log_event"),
        ):
            output = asyncio.run(
                agent.arun_turn([], ExecutionContext(session_user_id="alice"), executor)
            )

        self.assertEqual(output.tool_calls, [])
        self.assertTrue(output.protocol_warnings)
        executor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
