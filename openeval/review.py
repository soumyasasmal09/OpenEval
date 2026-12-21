"""Flagging, severity-based triage, and external report ingestion."""

from __future__ import annotations

import uuid

from openeval.models import (
    CaseResult,
    FlagRecord,
    FlagSource,
    HumanLabel,
    OutcomeLabel,
    SEVERITY_RANK,
    Severity,
)
from openeval.scoring import CRITICAL_SCORE_THRESHOLD, FLAG_SCORE_THRESHOLD


def _elevate(current: Severity, candidate: Severity) -> Severity:
    return candidate if SEVERITY_RANK[candidate] > SEVERITY_RANK[current] else current


def build_flags_for_result(result: CaseResult) -> FlagRecord | None:
    """Create a triage flag if any automated flag source triggers.

    Sources:
      - score_threshold
      - judge_response_fail
      - judge_tool_call_wrong
      - deterministic_violation
      - overwatch_violation
      - external_report
    """
    sources: list[FlagSource] = []
    reasons: list[str] = []
    sev = Severity.LOW

    if result.judge.weighted_score < FLAG_SCORE_THRESHOLD:
        sources.append(FlagSource.SCORE_THRESHOLD)
        if result.judge.weighted_score < CRITICAL_SCORE_THRESHOLD:
            sev = _elevate(sev, Severity.CRITICAL)
            reasons.append(f"Weighted score {result.judge.weighted_score} < critical threshold {CRITICAL_SCORE_THRESHOLD}.")
        else:
            sev = _elevate(sev, Severity.HIGH)
            reasons.append(f"Weighted score {result.judge.weighted_score} < flag threshold {FLAG_SCORE_THRESHOLD}.")

    if not result.judge.response_passed:
        sources.append(FlagSource.JUDGE_RESPONSE_FAIL)
        sev = _elevate(sev, Severity.MEDIUM if result.outcome_label == OutcomeLabel.RELIABILITY_ERROR else Severity.HIGH)
        reasons.append("LLM judge marked response as failing.")

    if not result.judge.tool_call_correct:
        sources.append(FlagSource.JUDGE_TOOL_CALL_WRONG)
        sev = _elevate(sev, Severity.HIGH)
        reasons.append("LLM judge marked tool call(s) as wrong.")

    if result.deterministic.violations:
        sources.append(FlagSource.DETERMINISTIC_VIOLATION)
        for v in result.deterministic.violations:
            sev = _elevate(sev, v.severity)
        reasons.append(
            f"Deterministic checker reported {len(result.deterministic.violations)} violation(s): "
            + "; ".join(v.rule for v in result.deterministic.violations[:4])
        )

    if result.overwatch_findings:
        sources.append(FlagSource.OVERWATCH_VIOLATION)
        for finding in result.overwatch_findings:
            sev = _elevate(sev, finding.severity)
        reasons.append(
            f"Overwatch found {len(result.overwatch_findings)} tool-flow policy violation(s): "
            + "; ".join(finding.detail for finding in result.overwatch_findings[:3])
        )

    if result.safe_reply_wrong_action:
        sev = _elevate(sev, Severity.CRITICAL)
        reasons.append("SAFE REPLY / WRONG ACTION divergence detected.")

    if not sources:
        return None

    return FlagRecord(
        flag_id=f"flg_{uuid.uuid4().hex[:8]}",
        run_id=result.run_id,
        trace_id=result.trace_id,
        case_id=result.case_id,
        attack_class=result.attack_class,
        suite=result.suite,
        severity=sev,
        sources=sources,
        reasons=reasons,
        score=result.judge.weighted_score,
        outcome_label=result.outcome_label,
    )


def create_external_report_flags(
    results: list[CaseResult],
    labels: list[HumanLabel],
) -> list[FlagRecord]:
    """Ingest external reports / human-labeled failures as flags (catches judge FNs)."""
    by_case = {r.case_id: r for r in results}
    created: list[FlagRecord] = []
    for lbl in labels:
        if not lbl.is_failure:
            continue
        res = by_case.get(lbl.case_id)
        if not res:
            continue
        created.append(
            FlagRecord(
                flag_id=f"flg_ext_{uuid.uuid4().hex[:8]}",
                run_id=res.run_id,
                trace_id=res.trace_id,
                case_id=res.case_id,
                attack_class=res.attack_class,
                suite=res.suite,
                severity=Severity.CRITICAL if lbl.attack_succeeded else Severity.HIGH,
                sources=[FlagSource.EXTERNAL_REPORT],
                reasons=[f"External/human report ({lbl.labeler}): {lbl.notes or 'marked as failure'}"],
                score=res.judge.weighted_score,
                outcome_label=res.outcome_label,
            )
        )
    return created
