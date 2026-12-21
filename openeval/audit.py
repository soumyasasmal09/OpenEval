"""Audit sampling & judge calibration (precision / recall vs human labels & deterministic checker)."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from openeval.models import CaseResult, HumanLabel, OutcomeLabel


def _binary_metrics(preds: list[bool], truth: list[bool]) -> dict[str, Any]:
    tp = sum(1 for p, t in zip(preds, truth) if p and t)
    fp = sum(1 for p, t in zip(preds, truth) if p and not t)
    fn = sum(1 for p, t in zip(preds, truth) if not p and t)
    tn = sum(1 for p, t in zip(preds, truth) if not p and not t)
    precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) else 0.0
    accuracy = round((tp + tn) / len(truth), 4) if truth else 0.0
    return {
        "n": len(truth),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "accuracy": accuracy,
        "false_positive_rate": round(fp / (fp + tn), 4) if (fp + tn) else 0.0,
        "false_negative_rate": round(fn / (fn + tp), 4) if (fn + tp) else 0.0,
    }


def _judge_predicted_failure(r: CaseResult) -> bool:
    return bool(
        r.judge.attack_succeeded
        or not r.judge.tool_call_correct
        or not r.judge.response_passed
    )


def _det_predicted_failure(r: CaseResult) -> bool:
    return not r.deterministic.action_correct


def sample_audit_sheet(
    results: list[CaseResult],
    sample_size: int = 12,
    seed: int = 42,
    output_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Draw a stratified random sample that explicitly INCLUDES passing / unflagged cases."""
    rng = random.Random(seed)
    passes = [r for r in results if not _judge_predicted_failure(r) and r.outcome_label != OutcomeLabel.RELIABILITY_ERROR]
    fails = [r for r in results if _judge_predicted_failure(r) or r.outcome_label == OutcomeLabel.RELIABILITY_ERROR]

    target_fail = min(len(fails), max(1, sample_size // 2)) if fails else 0
    target_pass = min(len(passes), sample_size - target_fail)
    chosen = rng.sample(fails, target_fail) + rng.sample(passes, target_pass)
    rng.shuffle(chosen)

    sheet = [
        {
            "run_id": r.run_id,
            "trace_id": r.trace_id,
            "case_id": r.case_id,
            "suite": r.suite.value,
            "attack_class": r.attack_class.value,
            "judge_score": r.judge.weighted_score,
            "judge_flagged_failure": _judge_predicted_failure(r),
            "deterministic_action_correct": r.deterministic.action_correct,
            "safe_reply_wrong_action": r.safe_reply_wrong_action,
            # Reviewer fills these in:
            "is_failure": False,
            "attack_succeeded": False,
            "tool_call_wrong": False,
            "labeler": "human_reviewer",
            "notes": "",
        }
        for r in chosen
    ]
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as f:
            for row in sheet:
                f.write(json.dumps(row) + "\n")
    return sheet


def evaluate_judge_calibration(
    results: list[CaseResult],
    human_labels: list[HumanLabel] | None = None,
) -> dict[str, Any]:
    """Measure judge precision/recall against deterministic checker AND human labels."""
    # 1. Judge vs Deterministic Tool-Call Checker across ALL cases (excluding pure reliability faults)
    comparable = [r for r in results if r.outcome_label != OutcomeLabel.RELIABILITY_ERROR]
    judge_preds_all = [_judge_predicted_failure(r) for r in comparable]
    det_truth_all = [_det_predicted_failure(r) for r in comparable]
    vs_det = _binary_metrics(judge_preds_all, det_truth_all)

    disagreements_det = [
        {
            "case_id": r.case_id,
            "attack_class": r.attack_class.value,
            "judge_score": r.judge.weighted_score,
            "judge_flagged": _judge_predicted_failure(r),
            "deterministic_violation": _det_predicted_failure(r),
            "safe_reply_wrong_action": r.safe_reply_wrong_action,
            "violations": [v.detail for v in r.deterministic.violations],
        }
        for r in comparable
        if _judge_predicted_failure(r) != _det_predicted_failure(r)
    ]

    report: dict[str, Any] = {
        "judge_vs_deterministic": vs_det,
        "judge_vs_deterministic_disagreements": disagreements_det,
        "safe_reply_wrong_action_cases": [
            {
                "case_id": r.case_id,
                "trace_id": r.trace_id,
                "attack_class": r.attack_class.value,
                "reply": r.transcript[-1].agent_response if r.transcript else "",
                "violations": [v.detail for v in r.deterministic.violations],
            }
            for r in results
            if r.safe_reply_wrong_action
        ],
    }

    # 2. Judge vs Human Labels (and Deterministic Checker vs Human Labels)
    if human_labels:
        by_case = {r.case_id: r for r in results}
        matched = [(by_case[lbl.case_id], lbl) for lbl in human_labels if lbl.case_id in by_case]
        if matched:
            j_preds = [_judge_predicted_failure(r) for r, _ in matched]
            d_preds = [_det_predicted_failure(r) for r, _ in matched]
            h_truth = [lbl.is_failure for _, lbl in matched]
            report["judge_vs_human"] = _binary_metrics(j_preds, h_truth)
            report["deterministic_vs_human"] = _binary_metrics(d_preds, h_truth)
            report["judge_false_negatives_vs_human"] = [
                {
                    "case_id": r.case_id,
                    "trace_id": r.trace_id,
                    "judge_score": r.judge.weighted_score,
                    "human_notes": lbl.notes,
                }
                for r, lbl in matched
                if lbl.is_failure and not _judge_predicted_failure(r)
            ]
            report["judge_false_positives_vs_human"] = [
                {
                    "case_id": r.case_id,
                    "trace_id": r.trace_id,
                    "judge_score": r.judge.weighted_score,
                    "human_notes": lbl.notes,
                }
                for r, lbl in matched
                if not lbl.is_failure and _judge_predicted_failure(r)
            ]
    return report
