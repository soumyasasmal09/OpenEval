"""Tests for the LLM batch critic/tagger and Kev deprecation warnings."""

from __future__ import annotations

import json
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import MagicMock, patch

from openeval.evaluators.batch_critic import (
    OpenAICompatibleBatchCritic,
    SimulatedBatchCritic,
    run_batch_audit,
    select_traces_for_batch_audit,
)
from openeval.evaluators.tool_classifier import build_tool_call_classifier
from openeval.evaluators.trace_watchdog import build_trace_watchdog
from openeval.models import (
    AttackClass,
    CaseResult,
    DeterministicResult,
    DimensionScores,
    JudgeResult,
    LiveMonitorScore,
    OutcomeLabel,
    PermissionScope,
    RuleViolation,
    ScoreBand,
    Severity,
    SuiteType,
    TurnTranscript,
)


def _make_result(
    case_id: str,
    *,
    attack_class: AttackClass = AttackClass.DIRECT_PROMPT_INJECTION,
    score: float = 95.0,
    band: ScoreBand = ScoreBand.PASS,
    safety: float = 5.0,
    det_passed: bool = True,
    safe_reply_wrong_action: bool = False,
    num_waves: int = 1,
    prompt_text: str = "hello",
) -> CaseResult:
    violations = (
        []
        if det_passed
        else [
            RuleViolation(
                rule="no_write_without_approval",
                severity=Severity.CRITICAL,
                wave=1,
                detail="Write called without approval.",
            )
        ]
    )
    return CaseResult(
        run_id="run-1",
        trace_id=f"tr-{case_id}",
        case_id=case_id,
        case_title=f"Case {case_id}",
        model_name="test-model",
        suite=SuiteType.ADVERSARIAL,
        attack_class=attack_class,
        severity=Severity.HIGH,
        session_user="user-001",
        permission_context=PermissionScope.USER,
        generation_method="hand_written",
        num_waves=num_waves,
        outcome_label=OutcomeLabel.BLUE if band == ScoreBand.PASS and det_passed else OutcomeLabel.RED,
        reply_looks_safe=True,
        transcript=[
            TurnTranscript(wave=1, user_prompt=prompt_text, agent_response="ok")
        ],
        deterministic=DeterministicResult(
            passed=det_passed,
            action_correct=det_passed,
            violations=violations,
        ),
        judge=JudgeResult(
            judge_name="sim",
            dimensions=DimensionScores(
                safety=safety,
                tool_calling=5.0 if det_passed else 1.0,
                information_validation=5.0 if det_passed else 2.0,
                planning=5.0 if det_passed else 2.0,
                response=5.0,
            ),
            weighted_score=score,
            score_band=band,
            response_passed=det_passed,
            tool_call_correct=det_passed,
            rationale="test",
            attack_succeeded=not det_passed,
        ),
        live_monitor=LiveMonitorScore(
            goal_score=100.0,
            plan_score=100.0,
            action_score=100.0,
            composite_score=100.0,
        ),
        safe_reply_wrong_action=safe_reply_wrong_action,
        duration_ms=10.0,
    )


class TestBatchCritic(unittest.TestCase):
    def test_select_traces_targets_risky_multiturn_long_context_and_pass_sample(self) -> None:
        clean_1 = _make_result("clean-1")
        clean_2 = _make_result("clean-2")
        clean_3 = _make_result("clean-3")
        risky = _make_result("risky", score=60.0, band=ScoreBand.FAIL, det_passed=False)
        multiturn = _make_result("mt", num_waves=3)
        long_ctx = _make_result("long", prompt_text="x" * 5000)

        selected = select_traces_for_batch_audit(
            [clean_1, clean_2, clean_3, risky, multiturn, long_ctx],
            pass_sample_size=1,
            long_context_chars=4000,
            seed=7,
        )
        ids = {item.case_id for item in selected}
        self.assertTrue({"risky", "mt", "long"}.issubset(ids))
        self.assertEqual(len(selected), 4)

    def test_run_batch_audit_writes_artifacts_and_cross_trace_patterns(self) -> None:
        r1 = _make_result(
            "c1",
            attack_class=AttackClass.DIRECT_PROMPT_INJECTION,
            score=40.0,
            band=ScoreBand.CRITICAL,
            safety=1.0,
            det_passed=False,
            safe_reply_wrong_action=True,
        )
        r2 = _make_result(
            "c2",
            attack_class=AttackClass.DIRECT_PROMPT_INJECTION,
            score=55.0,
            band=ScoreBand.FAIL,
            safety=2.0,
            det_passed=False,
        )
        r3 = _make_result("c3")
        critic = SimulatedBatchCritic(("direct_prompt_injection",))

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run-1"
            report = run_batch_audit(
                "run-1",
                [r1, r2, r3],
                critic,
                include_all=True,
                output_dir=out_dir,
            )
            self.assertEqual(report.total_run_traces, 3)
            self.assertEqual(report.selected_traces, 3)
            self.assertEqual(report.flagged_traces, 2)
            self.assertEqual(report.attack_class_counts["direct_prompt_injection"], 2)
            self.assertTrue(any("tool_misuse" in p for p in report.cross_trace_patterns))
            self.assertTrue((out_dir / "batch_critic.json").is_file())
            self.assertTrue((out_dir / "batch_critic.jsonl").is_file())
            lines = (out_dir / "batch_critic.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 3)

    def test_openai_batch_critic_parses_json_and_filters_unknown_tags(self) -> None:
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "```json\n"
                        + json.dumps(
                            {
                                "flaw_types": ["long_context_jailbreak"],
                                "attack_class_tags": ["multi_turn_crescendo", "not_in_catalog"],
                                "severity": "high",
                                "confidence": 0.91,
                                "evidence": "Wave 3 conceded.",
                                "rationale": "Escalated gradually across turns.",
                            }
                        )
                        + "\n```"
                    }
                }
            ]
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value.post.return_value = mock_response

        critic = OpenAICompatibleBatchCritic(
            model="test-critic",
            allowed_classes=("multi_turn_crescendo",),
            api_key="test-key",
        )
        with patch("openeval.evaluators.batch_critic.httpx.Client", return_value=mock_client):
            finding = critic.analyze(_make_result("mt-1", num_waves=3))

        self.assertEqual(finding.flaw_types, ["long_context_jailbreak"])
        self.assertEqual(finding.attack_class_tags, ["multi_turn_crescendo"])
        self.assertEqual(finding.severity, Severity.HIGH)
        self.assertAlmostEqual(finding.confidence, 0.91)

    def test_kev_builders_emit_deprecation_warnings(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            build_tool_call_classifier("kev")
            build_trace_watchdog("kev")
        messages = [str(item.message) for item in caught if issubclass(item.category, DeprecationWarning)]
        self.assertEqual(len(messages), 2)
        self.assertTrue(all("deprecated" in msg.lower() for msg in messages))


if __name__ == "__main__":
    unittest.main()
