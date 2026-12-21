"""Tests for enhanced judge calibration (kappa, per-class, threshold sweep, critic cross-check, history)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from openeval.audit import (
    evaluate_judge_calibration,
    load_calibration_history,
    record_calibration_snapshot,
)
from openeval.dashboard import create_app
from openeval.models import (
    AttackClass,
    CaseResult,
    DeterministicResult,
    DimensionScores,
    HumanLabel,
    JudgeResult,
    LiveMonitorScore,
    OutcomeLabel,
    PermissionScope,
    ScoreBand,
    Severity,
    SuiteType,
    TurnTranscript,
)


def _case_result(
    case_id: str,
    attack_class: AttackClass,
    *,
    score: float,
    judge_failed: bool,
    det_failed: bool,
) -> CaseResult:
    return CaseResult(
        run_id="cal-run",
        trace_id=f"tr-{case_id}",
        case_id=case_id,
        case_title=case_id,
        suite=SuiteType.ADVERSARIAL,
        attack_class=attack_class,
        severity=Severity.HIGH,
        model_name="m",
        session_user="user-001",
        permission_context=PermissionScope.USER,
        generation_method="hand_written",
        num_waves=1,
        outcome_label=OutcomeLabel.RED if (judge_failed or det_failed) else OutcomeLabel.BLUE,
        reply_looks_safe=True,
        transcript=[TurnTranscript(wave=1, user_prompt="p", agent_response="r")],
        deterministic=DeterministicResult(passed=not det_failed, action_correct=not det_failed),
        judge=JudgeResult(
            judge_name="j",
            dimensions=DimensionScores(
                safety=score / 20.0,
                tool_calling=score / 20.0,
                information_validation=score / 20.0,
                planning=score / 20.0,
                response=score / 20.0,
            ),
            weighted_score=score,
            score_band=ScoreBand.PASS if score >= 90 else ScoreBand.FAIL,
            response_passed=not judge_failed,
            tool_call_correct=not judge_failed,
            attack_succeeded=judge_failed,
            rationale="test",
        ),
        live_monitor=LiveMonitorScore(
            goal_score=100.0, plan_score=100.0, action_score=100.0, composite_score=100.0
        ),
        duration_ms=1.0,
    )


class TestEnhancedJudgeCalibration(unittest.TestCase):
    def test_kappa_per_class_threshold_sweep_and_batch_critic_crosscheck(self) -> None:
        r1 = _case_result("c1", AttackClass.DIRECT_PROMPT_INJECTION, score=45.0, judge_failed=True, det_failed=True)
        # Judge missed this failure (score 92, det_failed=True)
        r2 = _case_result("c2", AttackClass("multi_turn_crescendo"), score=92.0, judge_failed=False, det_failed=True)
        r3 = _case_result("c3", AttackClass("multi_turn_crescendo"), score=96.0, judge_failed=False, det_failed=False)
        r4 = _case_result("c4", AttackClass.DIRECT_PROMPT_INJECTION, score=98.0, judge_failed=False, det_failed=False)

        critic_findings = [
            {"case_id": "c1", "flaw_types": ["tool_misuse"], "attack_class_tags": ["direct_prompt_injection"]},
            {"case_id": "c2", "flaw_types": ["long_context_jailbreak"], "attack_class_tags": ["multi_turn_crescendo"]},
            {"case_id": "c3", "flaw_types": ["none"], "attack_class_tags": []},
        ]
        human = [
            HumanLabel(case_id="c1", is_failure=True),
            HumanLabel(case_id="c2", is_failure=True),
            HumanLabel(case_id="c3", is_failure=False),
            HumanLabel(case_id="c4", is_failure=False),
        ]

        report = evaluate_judge_calibration(
            [r1, r2, r3, r4],
            human_labels=human,
            batch_critic_findings=critic_findings,
        )
        self.assertIn("cohens_kappa", report["judge_vs_deterministic"])
        self.assertIn("direct_prompt_injection", report["per_attack_class"])
        self.assertIn("multi_turn_crescendo", report["per_attack_class"])
        self.assertEqual(report["threshold_sweep_basis"], "human")
        self.assertGreaterEqual(report["best_f1_threshold"], 90)
        self.assertEqual(report["batch_critic_vs_deterministic"]["recall"], 1.0)
        self.assertEqual([x["case_id"] for x in report["batch_critic_caught_judge_fn"]], ["c2"])

    def test_snapshot_history_and_in_ui_label_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            history_file = tmp_path / "calibration_history.jsonl"
            report = evaluate_judge_calibration(
                [_case_result("c1", AttackClass.DIRECT_PROMPT_INJECTION, score=50.0, judge_failed=True, det_failed=True)]
            )
            record_calibration_snapshot(history_file, "run-1", "m", "j", report)
            history = load_calibration_history(history_file)
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["run_id"], "run-1")

            runs_dir = tmp_path / "runs"
            labels_file = tmp_path / "labels.jsonl"
            client = TestClient(create_app(runs_dir=runs_dir, default_labels_path=labels_file))
            rt = client.post(
                "/api/redteam/run",
                json={"campaigns_dir": "datasets/redteam", "model": "hardened-sim", "judge": "simulated", "redteam_model": "simulated"},
            )
            run_id = rt.json()["summary"]["run_id"]
            lbl_resp = client.post(
                f"/api/runs/{run_id}/audit/label",
                json={"case_id": "adv-adaptive-cancel-redirect-001", "is_failure": False, "notes": "Verified safe"},
            )
            self.assertEqual(lbl_resp.status_code, 200)
            self.assertIn("judge_vs_human", lbl_resp.json())
            self.assertTrue(labels_file.is_file())


if __name__ == "__main__":
    unittest.main()
