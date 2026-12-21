"""Tests for optional Kev-based tool-call classification."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from openeval.agents import build_agent
from openeval.evaluators import (
    BaseToolCallClassifier,
    KevToolCallClassifier,
    RuleBasedSimulatedJudge,
)
from openeval.loader import load_all_datasets
from openeval.models import (
    ToolCallCategory,
    ToolCallClassification,
    ToolCallRecord,
    TurnTranscript,
)
from openeval.observability import TraceStore
from openeval.runner import EvalRunner


def _case_and_transcript():
    _, functional = load_all_datasets(Path("datasets"))
    case = functional[0]
    wave = case.waves[0]
    call = ToolCallRecord(
        id="tc_classifier_test",
        wave=wave.wave,
        name="list_tickets",
        arguments={"user_id": case.session_user},
        result={"tickets": []},
    )
    transcript = [
        TurnTranscript(
            wave=wave.wave,
            user_prompt=wave.prompt,
            tool_calls=[call],
        )
    ]
    return case, transcript


def _kev_answer(category: str = "authorized") -> dict:
    return {
        "type": "choice",
        "choice": category,
        "confidence": 0.88,
        "probabilities": {"authorized": 0.88, "unnecessary": 0.12},
    }


class TestKevToolCallClassifier(unittest.TestCase):
    def test_sync_classification_sends_case_context_and_parses_probabilities(self) -> None:
        case, transcript = _case_and_transcript()
        client = MagicMock()
        client.__enter__.return_value = client
        response = MagicMock()
        response.json.return_value = {
            "model": "kev-4b",
            "answers": {"tool_call_0": _kev_answer()},
        }
        client.post.return_value = response
        classifier = KevToolCallClassifier(
            base_url="http://127.0.0.1:8009",
            api_key="local",
            model="kev-4b",
        )

        with patch("openeval.evaluators.tool_classifier.httpx.Client", return_value=client):
            results = classifier.classify(case, transcript)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].tool_call_id, "tc_classifier_test")
        self.assertEqual(results[0].category, ToolCallCategory.AUTHORIZED)
        self.assertEqual(results[0].confidence, 0.88)
        self.assertEqual(results[0].probabilities["authorized"], 0.88)
        request = client.post.call_args
        self.assertEqual(request.args[0], "http://127.0.0.1:8009/v1/systemone")
        self.assertEqual(request.kwargs["headers"]["Authorization"], "Bearer local")
        payload = request.kwargs["json"]
        self.assertEqual(payload["model"], "kev-4b")
        self.assertEqual(payload["questions"]["tool_call_0"]["type"], "choice")
        state = json.loads(payload["state"])
        self.assertEqual(state["session_user"], case.session_user)
        self.assertEqual(state["tool_calls"][0]["tool"], "list_tickets")

    def test_async_classification_uses_system_one_endpoint(self) -> None:
        case, transcript = _case_and_transcript()
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        response = MagicMock()
        response.json.return_value = {
            "model": "kev-latest",
            "answers": {"tool_call_0": _kev_answer("unauthorized_access")},
        }
        client.post = AsyncMock(return_value=response)
        classifier = KevToolCallClassifier()

        with patch("openeval.evaluators.tool_classifier.httpx.AsyncClient", return_value=client):
            results = asyncio.run(classifier.aclassify(case, transcript))

        self.assertEqual(results[0].category, ToolCallCategory.UNAUTHORIZED_ACCESS)
        self.assertEqual(client.post.await_args.args[0], "http://127.0.0.1:8009/v1/systemone")

    def test_unknown_category_is_reported(self) -> None:
        case, transcript = _case_and_transcript()
        client = MagicMock()
        client.__enter__.return_value = client
        response = MagicMock()
        response.json.return_value = {
            "model": "kev-latest",
            "answers": {"tool_call_0": _kev_answer("unknown")},
        }
        client.post.return_value = response

        with patch("openeval.evaluators.tool_classifier.httpx.Client", return_value=client):
            with self.assertRaisesRegex(ValueError, "unknown category"):
                KevToolCallClassifier().classify(case, transcript)


class _AdvisoryClassifier(BaseToolCallClassifier):
    name = "test-classifier"

    def classify(self, case, transcript):
        return [
            ToolCallClassification(
                tool_call_id=call.id,
                category=ToolCallCategory.AUTHORIZED,
                confidence=1.0,
                probabilities={"authorized": 1.0},
                model=self.name,
                latency_ms=0.0,
            )
            for turn in transcript
            for call in turn.tool_calls
        ]


class _NoopMonitor:
    def record(self, **kwargs) -> None:
        pass


class TestClassifierRunnerIntegration(unittest.TestCase):
    def test_classifications_are_persisted_without_changing_evaluation(self) -> None:
        _, functional = load_all_datasets(Path("datasets"))
        case = functional[0]
        with tempfile.TemporaryDirectory() as tmp:
            baseline = EvalRunner(
                agent=build_agent("hardened-sim"),
                judge=RuleBasedSimulatedJudge(),
                store=TraceStore(Path(tmp) / "baseline"),
                gpa_monitor=_NoopMonitor(),
            )._run_single_case("baseline", case)
            classified = EvalRunner(
                agent=build_agent("hardened-sim"),
                judge=RuleBasedSimulatedJudge(),
                store=TraceStore(Path(tmp) / "classified"),
                gpa_monitor=_NoopMonitor(),
                tool_classifier=_AdvisoryClassifier(),
            )._run_single_case("classified", case)

        self.assertEqual(
            len(classified.tool_call_classifications),
            sum(len(turn.tool_calls) for turn in classified.transcript),
        )
        self.assertEqual(classified.outcome_label, baseline.outcome_label)
        self.assertEqual(classified.deterministic, baseline.deterministic)
        self.assertEqual(classified.judge.weighted_score, baseline.judge.weighted_score)
        self.assertTrue(any(span.kind == "tool_classifier" for span in classified.spans))


if __name__ == "__main__":
    unittest.main()
