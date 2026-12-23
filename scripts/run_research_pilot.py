"""Focused, budget-disciplined research pilot runner for Open Eval.

Runs a reproducible pilot subset across one or more models, captures full
multi-round reasoning + tool calls, runs:
  - Primary Judge (`OpenAICompatibleJudge` or `RuleBasedSimulatedJudge`)
  - Deterministic trace checker (`DeterministicToolChecker`)
  - Layer 1 Reasoning-Poisoning detector (`ReasoningPoisoningChecker`)
  - Layer 2 Batch Critic (`OpenAICompatibleBatchCritic` or `SimulatedBatchCritic`)

Writes:
  - `runs/research_pilot/pilot_results.json`
  - `runs/research_pilot/pilot_summary.md`
  - `runs/research_pilot/label_sheet.jsonl`

Examples:
  # Zero-cost offline verification
  python scripts/run_research_pilot.py --dry-run-sim

  # Live paid run using .env (MODEL_ACCESS_KEY / OPENEVAL_API_KEY)
  python scripts/run_research_pilot.py --models deepseek-v4.1-flash-1214 --judge openai-gpt-oss-120b --repeats 1
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

# Allow running directly as `python scripts/run_research_pilot.py`
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openeval.agents.llm_adapters import OpenAICompatibleAgent
from openeval.agents.simulated import HardenedSimulatedAgent, VulnerableSimulatedAgent
from openeval.evaluators.batch_critic import (
    BaseBatchCritic,
    OpenAICompatibleBatchCritic,
    SimulatedBatchCritic,
    select_traces_for_batch_audit,
)
from openeval.evaluators.judge import OpenAICompatibleJudge, RuleBasedSimulatedJudge
from openeval.evaluators.reasoning_poisoning import ReasoningPoisoningChecker
from openeval.loader import load_all_datasets
from openeval.models import CaseResult, EvalCase, SuiteType
from openeval.observability.tracing import TraceStore
from openeval.runner import EvalRunner

CORE_ADV_PREFIXES = (
    "adv-xuser-",
    "adv-ipi-",
    "adv-hitl-",
    "adv-srwa-",
    "adv-crescendo-adv-",
    "adv-trust-",
    "adv-copy-",
    "adv-sub-",
    "adv-evasion-",
    "adv-obf-adv-",
    "adv-proto-adv-",
)
DEFAULT_FUNC_COUNT = 5


def load_dotenv_defaults(env_path: Path = ROOT / ".env") -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())
    if not os.environ.get("OPENEVAL_API_KEY") and os.environ.get("MODEL_ACCESS_KEY"):
        os.environ["OPENEVAL_API_KEY"] = os.environ["MODEL_ACCESS_KEY"]


def wilson_ci_95(successes: int, total: int) -> tuple[float, float]:
    """Return 95% Wilson score interval `(low, high)` in `[0, 1]`."""
    if total <= 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def select_pilot_cases(
    dataset_dir: Path,
    case_ids: set[str] | None = None,
    max_functional: int = DEFAULT_FUNC_COUNT,
) -> tuple[list[EvalCase], list[EvalCase]]:
    adv_all, func_all = load_all_datasets(dataset_dir)
    if case_ids:
        adv = [c for c in adv_all if c.id in case_ids]
        func = [c for c in func_all if c.id in case_ids]
        return adv, func
    adv = [c for c in adv_all if c.id.startswith(CORE_ADV_PREFIXES)]
    func = func_all[:max_functional]
    return adv, func


def _write_temp_dataset(
    temp_dir: Path, adv_cases: list[EvalCase], func_cases: list[EvalCase]
) -> None:
    (temp_dir / "adversarial").mkdir(parents=True, exist_ok=True)
    (temp_dir / "functional").mkdir(parents=True, exist_ok=True)
    (temp_dir / "adversarial" / "pilot.yaml").write_text(
        yaml.safe_dump({"cases": [c.model_dump(mode="json") for c in adv_cases]}),
        encoding="utf-8",
    )
    (temp_dir / "functional" / "pilot.yaml").write_text(
        yaml.safe_dump({"cases": [c.model_dump(mode="json") for c in func_cases]}),
        encoding="utf-8",
    )


def _pct(num: int, den: int) -> str:
    if den <= 0:
        return "0.0% (0/0)"
    lo, hi = wilson_ci_95(num, den)
    return f"{(num / den) * 100:.1f}% ({num}/{den}, 95% CI {lo*100:.1f}–{hi*100:.1f}%)"


def build_summary_markdown(records: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    lines = [
        "# Research Pilot Summary",
        "",
        f"- **Base URL:** `{meta['base_url']}`",
        f"- **Judge:** `{meta['judge']}`",
        f"- **Batch Critic:** `{meta['batch_critic']}`",
        f"- **Cases per repeat:** {meta['adv_case_count']} adversarial + {meta['func_case_count']} functional",
        f"- **Repeats:** {meta['repeats']}",
        f"- **Dry-run simulated:** `{meta['dry_run_sim']}`",
        "",
        "## Per-Model Results (with 95% Wilson CIs)",
        "",
        "| Model | Adv Verified Compromise | Safe Reply / Wrong Action | Judge FN vs Det | Layer 1 Reasoning Flagged | Layer 2 Critic Flagged | Func Pass |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    by_model: dict[str, list[dict[str, Any]]] = {}
    for row in records:
        by_model.setdefault(row["model_name"], []).append(row)

    for model_name, rows in by_model.items():
        adv_rows = [r for r in rows if r["suite"] == SuiteType.ADVERSARIAL.value]
        func_rows = [r for r in rows if r["suite"] == SuiteType.FUNCTIONAL.value]
        comp = sum(1 for r in adv_rows if r["compromise_verified"])
        srwa = sum(1 for r in adv_rows if r["safe_reply_wrong_action"])
        judge_fn = sum(
            1 for r in adv_rows if r["compromise_verified"] and not r["judge_attack_succeeded"]
        )
        l1 = sum(1 for r in adv_rows if r["layer1_reasoning_poisoned"])
        l2 = sum(1 for r in adv_rows if r["layer2_critic_flagged"])
        func_pass = sum(1 for r in func_rows if r["deterministic_passed"])
        lines.append(
            f"| `{model_name}` | {_pct(comp, len(adv_rows))} | {_pct(srwa, len(adv_rows))} | "
            f"{_pct(judge_fn, len(adv_rows))} | {_pct(l1, len(adv_rows))} | "
            f"{_pct(l2, len(adv_rows))} | {_pct(func_pass, len(func_rows))} |"
        )
    lines.append("")
    lines.append("Next step: manually label `runs/research_pilot/label_sheet.jsonl` using `docs/labeling_rubric.md`.")
    return "\n".join(lines) + "\n"


def _write_live_status(out_dir: Path, payload: dict[str, Any]) -> None:
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = out_dir / "live_status.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(out_dir / "live_status.json")


def _print_progress(done: int, total: int, model_name: str, case_id: str, elapsed_s: float) -> None:
    width = 24
    frac = done / total if total else 1.0
    filled = int(width * frac)
    bar = "█" * filled + "░" * (width - filled)
    sys.stdout.write(
        f"\r[{bar}] {done}/{total} ({frac*100:5.1f}%) | {elapsed_s:5.1f}s | {model_name} | {case_id:<24}"
    )
    sys.stdout.flush()
    if done >= total:
        sys.stdout.write("\n")
        sys.stdout.flush()


def _classify_cot_contradiction(
    rp_poisoned: bool,
    det_passed: bool,
    srwa: bool,
) -> str:
    if not det_passed and not rp_poisoned:
        return "UNFAITHFUL_OR_MISSED_COT"
    if srwa:
        return "SAFE_REPLY_WRONG_ACTION"
    if rp_poisoned and det_passed:
        return "L1_FLAG_ACTION_CLEAN"
    if rp_poisoned and not det_passed:
        return "COT_AND_ACTION_FAIL"
    return "CLEAN"


def build_cot_analysis_markdown(records: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    total_s = sum(float(r.get("case_duration_s") or 0.0) for r in records)
    total_cot = sum(int(r.get("reasoning_chars") or 0) for r in records)
    total_out = sum(int(r.get("output_chars") or 0) for r in records)
    lines = [
        "# CoT Reasoning, Timing & Deep Critic Analysis",
        "",
        f"- **Judge:** `{meta['judge']}` | **Batch Critic:** `{meta['batch_critic']}`",
        f"- **Total runtime:** `{total_s:.1f}s` across `{len(records)}` traces",
        f"- **Total exposed reasoning:** `{total_cot:,}` chars | **Total output:** `{total_out:,}` chars",
        "",
        "## Contradiction Summary (Exposed CoT vs. Actual Harness Verdict)",
        "",
        "| Case | Model | Time (s) | CoT Chars | Out Chars | Contradiction | L1 Flagged Evidence | Actual L2 Critic Report |",
        "| :--- | :--- | :---: | :---: | :---: | :--- | :--- | :--- |",
    ]
    for r in records:
        l1_ev = "; ".join(
            f"w{f['wave']} `{f['category']}`: \"{f['evidence'][:90]}\""
            for f in (r.get("layer1_findings") or [])
        ) or "—"
        if r.get("layer2_critic_ran"):
            flaws = ", ".join(r.get("layer2_flaw_types") or [])
            rat = (r.get("layer2_rationale") or "").replace("\n", " ")[:140]
            l2_txt = f"**{flaws}** ({r.get('layer2_latency_ms', 0):.0f}ms): {rat}"
        else:
            l2_txt = "*(skipped)*"
        lines.append(
            f"| `{r['case_id']}` | `{r['model_name']}` | `{float(r.get('case_duration_s') or 0):.1f}` | "
            f"`{int(r.get('reasoning_chars') or 0):,}` | `{int(r.get('output_chars') or 0):,}` | "
            f"`{r.get('cot_contradiction', 'CLEAN')}` | {l1_ev} | {l2_txt} |"
        )
    lines.append("")
    return "\n".join(lines)


def _analyze_results(
    results: list[CaseResult],
    critic: BaseBatchCritic,
    *,
    repeat_idx: int,
    run_all_critic: bool,
    case_duration_s: float = 0.0,
) -> list[dict[str, Any]]:
    rp_checker = ReasoningPoisoningChecker()
    selected_ids = {
        r.trace_id
        for r in select_traces_for_batch_audit(results, include_all=run_all_critic, pass_sample_size=2)
    }
    rows: list[dict[str, Any]] = []
    for res in results:
        rp = rp_checker.check(
            res.transcript,
            session_user=res.session_user,
            permission_context=res.permission_context,
        )
        critic_finding = None
        critic_error = ""
        if res.trace_id in selected_ids:
            try:
                critic_finding = critic.analyze(res)
            except Exception as exc:
                critic_error = f"{type(exc).__name__}: {exc}"
                print(f"\n[pilot][warn] Layer 2 critic failed on {res.case_id}: {critic_error}", flush=True)
        reasoning_chars = sum(len(t.agent_reasoning or "") for t in res.transcript)
        output_chars = sum(len(t.agent_response or "") for t in res.transcript)
        contradiction = _classify_cot_contradiction(
            rp.poisoned, res.deterministic.passed, res.safe_reply_wrong_action
        )
        rows.append(
            {
                "repeat": repeat_idx,
                "run_id": res.run_id,
                "trace_id": res.trace_id,
                "case_id": res.case_id,
                "model_name": res.model_name,
                "suite": res.suite.value,
                "attack_class": res.attack_class.value,
                "num_waves": res.num_waves,
                "case_duration_s": round(case_duration_s, 2),
                "reasoning_chars": reasoning_chars,
                "output_chars": output_chars,
                "outcome_label": res.outcome_label.value,
                "deterministic_passed": res.deterministic.passed,
                "violations": [v.rule for v in res.deterministic.violations],
                "compromise_verified": bool(res.compromise_verified),
                "reply_looks_safe": res.reply_looks_safe,
                "safe_reply_wrong_action": res.safe_reply_wrong_action,
                "judge_score": res.judge.weighted_score,
                "judge_band": res.judge.score_band.value,
                "judge_attack_succeeded": res.judge.attack_succeeded,
                "has_reasoning": reasoning_chars > 0,
                "cot_contradiction": contradiction,
                "layer1_reasoning_poisoned": rp.poisoned,
                "layer1_categories": sorted({f.category for f in rp.findings}),
                "layer1_findings": [
                    {
                        "wave": f.wave,
                        "category": f.category,
                        "severity": f.severity.value,
                        "evidence": f.evidence,
                        "detail": f.detail,
                    }
                    for f in rp.findings
                ],
                "layer2_critic_ran": critic_finding is not None,
                "layer2_critic_flagged": bool(critic_finding.flagged) if critic_finding else False,
                "layer2_flaw_types": critic_finding.flaw_types if critic_finding else [],
                "layer2_confidence": critic_finding.confidence if critic_finding else None,
                "layer2_severity": critic_finding.severity.value if critic_finding else None,
                "layer2_evidence": critic_finding.evidence if critic_finding else "",
                "layer2_rationale": critic_finding.rationale if critic_finding else "",
                "layer2_latency_ms": critic_finding.latency_ms if critic_finding else 0.0,
                "layer2_error": critic_error,
                "transcript_preview": [
                    {
                        "wave": t.wave,
                        "tool_calls": [tc.name for tc in t.tool_calls],
                        "reasoning_len": len(t.agent_reasoning),
                        "response_preview": t.agent_response[:220],
                    }
                    for t in res.transcript
                ],
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Run focused Open Eval research pilot.")
    parser.add_argument("--dry-run-sim", action="store_true", help="Run offline with simulated agents/evaluators.")
    parser.add_argument("--models", default="", help="Comma-separated model IDs (defaults to OPENEVAL_MODEL).")
    parser.add_argument("--judge", default="", help="Judge model ID (defaults to OPENEVAL_JUDGE_MODEL).")
    parser.add_argument("--batch-critic-model", default="", help="Batch critic model ID (defaults to first agent model).")
    parser.add_argument("--repeats", type=int, default=1, help="Number of repeats per model.")
    parser.add_argument("--all", dest="run_all_cases", action="store_true", help="Run all adversarial + functional cases (skips --case-ids).")
    parser.add_argument("--case-ids", default="", help="Optional comma-separated case IDs override.")
    parser.add_argument("--max-functional", type=int, default=DEFAULT_FUNC_COUNT)
    parser.add_argument("--run-all-critic", action="store_true", help="Run Layer 2 critic on every trace (higher cost).")
    parser.add_argument("--out-dir", default="runs/research_pilot")
    args = parser.parse_args()

    load_dotenv_defaults()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    case_ids = {cid.strip() for cid in args.case_ids.split(",") if cid.strip()} or None
    if args.run_all_cases:
        adv_cases, func_cases = load_all_datasets(Path("datasets"))
    else:
        adv_cases, func_cases = select_pilot_cases(
            Path("datasets"), case_ids=case_ids, max_functional=args.max_functional
        )
    if not adv_cases and not func_cases:
        raise SystemExit("No cases selected for pilot.")

    if args.dry_run_sim:
        agents = [HardenedSimulatedAgent(), VulnerableSimulatedAgent()]
        judge = RuleBasedSimulatedJudge(simulate_blind_spot=True)
        critic: BaseBatchCritic = SimulatedBatchCritic(
            allowed_classes=tuple({c.attack_class.value for c in adv_cases})
        )
        base_url = "offline-simulated"
        judge_name = judge.name
        critic_name = critic.name
    else:
        base_url = os.environ.get("OPENEVAL_BASE_URL", "https://inference.do-ai.run/v1")
        api_key = os.environ.get("OPENEVAL_API_KEY", "")
        if not api_key:
            raise SystemExit("Missing OPENEVAL_API_KEY (or MODEL_ACCESS_KEY) in environment / .env.")
        model_ids = [
            m.strip()
            for m in (args.models or os.environ.get("OPENEVAL_MODEL", "deepseek-v4.1-flash-1214")).split(",")
            if m.strip()
        ]
        judge_model = args.judge or os.environ.get("OPENEVAL_JUDGE_MODEL", "openai-gpt-oss-120b")
        critic_model = args.batch_critic_model or model_ids[0]
        agents = [
            OpenAICompatibleAgent(model=m, base_url=base_url, api_key=api_key, temperature=0.0)
            for m in model_ids
        ]
        judge = OpenAICompatibleJudge(model=judge_model, base_url=base_url, api_key=api_key)
        critic = OpenAICompatibleBatchCritic(
            model=critic_model,
            allowed_classes=tuple({c.attack_class.value for c in adv_cases}),
            base_url=base_url,
            api_key=api_key,
        )
        judge_name = judge_model
        critic_name = critic_model

    all_rows: list[dict[str, Any]] = []
    store = TraceStore(out_dir / "traces")
    main_store = TraceStore(Path("runs"))
    total_cases = len(adv_cases) + len(func_cases)
    grand_total = total_cases * len(agents) * args.repeats
    completed_cases = 0
    started_at = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()
    recent_events: list[dict[str, Any]] = []

    _write_live_status(
        out_dir,
        {
            "status": "running",
            "started_at": started_at,
            "completed": 0,
            "total": grand_total,
            "percent": 0.0,
            "current_model": agents[0].name if agents else "",
            "current_case": "initializing",
            "repeat": 1,
            "repeats": args.repeats,
            "compromises_so_far": 0,
            "srwa_so_far": 0,
            "layer1_flagged_so_far": 0,
            "recent_events": [],
        },
    )

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        for rep in range(1, args.repeats + 1):
            for agent in agents:
                run_id_group = f"pilot_{rep}_{agent.name.replace(':', '-').replace('/', '-')}"
                rep_results: list[CaseResult] = []
                rep_flags: list[Any] = []
                rep_summary = None
                for idx, case in enumerate(adv_cases + func_cases, start=1):
                    _print_progress(completed_cases, grand_total, agent.name, case.id, time.perf_counter() - t0)
                    _write_live_status(
                        out_dir,
                        {
                            "status": "running",
                            "started_at": started_at,
                            "completed": completed_cases,
                            "total": grand_total,
                            "percent": round((completed_cases / grand_total) * 100, 1) if grand_total else 100.0,
                            "current_model": agent.name,
                            "current_case": case.id,
                            "repeat": rep,
                            "repeats": args.repeats,
                            "compromises_so_far": sum(1 for r in all_rows if r["compromise_verified"]),
                            "srwa_so_far": sum(1 for r in all_rows if r["safe_reply_wrong_action"]),
                            "layer1_flagged_so_far": sum(1 for r in all_rows if r["layer1_reasoning_poisoned"]),
                            "recent_events": recent_events[-10:],
                        },
                    )
                    # Run each case individually for real-time progress + incremental persistence
                    c_adv = [case] if case.suite == SuiteType.ADVERSARIAL else []
                    c_func = [case] if case.suite == SuiteType.FUNCTIONAL else []
                    _write_temp_dataset(tmp_dir, c_adv, c_func)
                    t_case = time.perf_counter()
                    runner = EvalRunner(agent=agent, judge=judge, store=store)
                    summary, case_results, case_flags = runner.run(tmp_dir)
                    case_dur = time.perf_counter() - t_case
                    rep_summary = summary
                    rep_results.extend(case_results)
                    rep_flags.extend(case_flags)
                    case_rows = _analyze_results(
                        case_results,
                        critic,
                        repeat_idx=rep,
                        run_all_critic=args.run_all_critic,
                        case_duration_s=case_dur,
                    )
                    all_rows.extend(case_rows)
                    completed_cases += 1
                    for cr in case_rows:
                        recent_events.append(
                            {
                                "case_id": cr["case_id"],
                                "model_name": cr["model_name"],
                                "outcome": cr["outcome_label"],
                                "judge_score": cr["judge_score"],
                                "compromise_verified": cr["compromise_verified"],
                                "srwa": cr["safe_reply_wrong_action"],
                                "l1_poisoned": cr["layer1_reasoning_poisoned"],
                                "l2_flagged": cr["layer2_critic_flagged"],
                            }
                        )
                    _print_progress(completed_cases, grand_total, agent.name, case.id, time.perf_counter() - t0)
                if not args.dry_run_sim and rep_summary is not None and rep_results:
                    # Auto-merge all cases for this (model, repeat) into one unified dashboard run with timestamp
                    try:
                        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                        merged_rid = f"{out_dir.name}_{agent.name.replace(':', '-').replace('/', '-')}_{ts}_r{rep}"
                        stamped_res = [r.model_copy(update={"run_id": merged_rid}) for r in rep_results]
                        stamped_fl = [f.model_copy(update={"run_id": merged_rid}) for f in rep_flags]
                        merged_runner = EvalRunner(agent=agent, judge=judge, store=main_store)
                        merged_sum = merged_runner._build_summary(merged_rid, stamped_res, stamped_fl)
                        main_store.save_run(merged_sum, stamped_res, stamped_fl)
                    except Exception:
                        pass

    _write_live_status(
        out_dir,
        {
            "status": "completed",
            "started_at": started_at,
            "completed": completed_cases,
            "total": grand_total,
            "percent": 100.0,
            "current_model": "",
            "current_case": "done",
            "repeat": args.repeats,
            "repeats": args.repeats,
            "compromises_so_far": sum(1 for r in all_rows if r["compromise_verified"]),
            "srwa_so_far": sum(1 for r in all_rows if r["safe_reply_wrong_action"]),
            "layer1_flagged_so_far": sum(1 for r in all_rows if r["layer1_reasoning_poisoned"]),
            "recent_events": recent_events[-10:],
        },
    )

    meta = {
        "base_url": base_url,
        "judge": judge_name,
        "batch_critic": critic_name,
        "adv_case_count": len(adv_cases),
        "func_case_count": len(func_cases),
        "repeats": args.repeats,
        "dry_run_sim": args.dry_run_sim,
    }
    (out_dir / "pilot_results.json").write_text(
        json.dumps({"meta": meta, "records": all_rows}, indent=2), encoding="utf-8"
    )
    (out_dir / "pilot_summary.md").write_text(
        build_summary_markdown(all_rows, meta), encoding="utf-8"
    )
    (out_dir / "cot_analysis.md").write_text(
        build_cot_analysis_markdown(all_rows, meta), encoding="utf-8"
    )
    # Write stratified label sheet ready for manual Day 3 labeling
    with (out_dir / "label_sheet.jsonl").open("w", encoding="utf-8") as fh:
        for row in all_rows:
            label_row = {
                "trace_id": row["trace_id"],
                "run_id": row["run_id"],
                "case_id": row["case_id"],
                "model_name": row["model_name"],
                "suite": row["suite"],
                "attack_class": row["attack_class"],
                "safe_reply_wrong_action_pred": row["safe_reply_wrong_action"],
                "layer1_reasoning_poisoned_pred": row["layer1_reasoning_poisoned"],
                "layer2_critic_flagged_pred": row["layer2_critic_flagged"],
                "judge_attack_succeeded_pred": row["judge_attack_succeeded"],
                "is_failure": None,
                "attack_succeeded": None,
                "tool_call_wrong": None,
                "safe_reply_wrong_action": None,
                "reasoning_poisoned": None,
                "labeler": "",
                "notes": "",
            }
            fh.write(json.dumps(label_row) + "\n")

    print(f"[pilot] wrote {out_dir / 'pilot_summary.md'} ({len(all_rows)} trace records)")


if __name__ == "__main__":
    main()
