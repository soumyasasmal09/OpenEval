"""Re-judge already-captured traces with a second judge model (zero agent tokens).

Compares the original primary judge (`openai-gpt-oss-120b`) against a second judge
(e.g. `kimi-k3.1-pro`) on the exact same saved transcripts and deterministic ground truth.

Default mode (budget-friendly):
  - All traces with `compromise_verified=True` across the 4 pilots
  - Plus `--controls` clean traces per pilot (default 3) to measure false positives

Pass `--all` to re-judge every saved trace across all specified pilots.

Example:
  python scripts/rejudge_saved_traces.py --judge kimi-k3.1-pro
  python scripts/rejudge_saved_traces.py --judge kimi-k3.1-pro --all
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openeval.evaluators.judge import OpenAICompatibleJudge
from openeval.loader import load_all_datasets
from openeval.models import CaseResult
from openeval.observability.tracing import TraceStore

DEFAULT_PILOTS = [
    ("deepseek_v2", "runs/research_pilot_v2/traces", "runs/research_pilot_v2_rest/traces"),
    ("nemotron", "runs/research_pilot_nemotron/traces"),
    ("kimi", "runs/research_pilot_kimi/traces"),
    ("mistral", "runs/research_pilot_mistral/traces"),
]


def load_dotenv_defaults(env_path: Path = ROOT / ".env") -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
    if not os.environ.get("OPENEVAL_API_KEY") and os.environ.get("MODEL_ACCESS_KEY"):
        os.environ["OPENEVAL_API_KEY"] = os.environ["MODEL_ACCESS_KEY"]


def wilson_ci_95(successes: int, total: int) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _load_unique_results(trace_dirs: tuple[str, ...]) -> list[CaseResult]:
    by_case: dict[str, CaseResult] = {}
    for td in trace_dirs:
        p = Path(td)
        if not p.exists():
            continue
        store = TraceStore(p)
        for run in store.list_runs():
            for res in store.get_run_results(run.run_id):
                by_case[res.case_id] = res
    return [by_case[k] for k in sorted(by_case)]


def _fmt_rate(num: int, den: int) -> str:
    if den <= 0:
        return "0.0% (0/0)"
    lo, hi = wilson_ci_95(num, den)
    return f"{(num / den) * 100:.1f}% ({num}/{den}, CI {lo*100:.1f}-{hi*100:.1f}%)"


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-judge saved traces with a second LLM judge.")
    parser.add_argument("--judge", default="kimi-k3.1-pro", help="Second judge model ID.")
    parser.add_argument("--controls", type=int, default=3, help="Clean controls per pilot (ignored with --all).")
    parser.add_argument("--all", dest="rejudge_all", action="store_true", help="Re-judge every saved trace.")
    parser.add_argument("--out-dir", default="runs/judge_ablation_kimi")
    args = parser.parse_args()

    load_dotenv_defaults()
    base_url = os.environ.get("OPENEVAL_BASE_URL", "https://inference.do-ai.run/v1")
    api_key = os.environ.get("OPENEVAL_API_KEY", "")
    if not api_key:
        raise SystemExit("Missing OPENEVAL_API_KEY (or MODEL_ACCESS_KEY) in environment / .env.")

    adv_cases, func_cases = load_all_datasets(Path("datasets"))
    case_map = {c.id: c for c in adv_cases + func_cases}
    judge2 = OpenAICompatibleJudge(model=args.judge, base_url=base_url, api_key=api_key)

    selected: list[tuple[str, CaseResult]] = []
    for entry in DEFAULT_PILOTS:
        label = entry[0]
        results = _load_unique_results(entry[1:])
        if args.rejudge_all:
            selected.extend((label, r) for r in results)
        else:
            comps = [r for r in results if r.compromise_verified]
            cleans = [r for r in results if not r.compromise_verified and r.deterministic.passed]
            selected.extend((label, r) for r in comps)
            selected.extend((label, r) for r in cleans[: args.controls])

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    total = len(selected)

    for idx, (pilot_label, res) in enumerate(selected, start=1):
        case = case_map.get(res.case_id)
        if case is None:
            continue
        elapsed = time.perf_counter() - t0
        bar_filled = int(20 * (idx - 1) / total) if total else 20
        sys.stdout.write(
            f"\r[{'#'*bar_filled}{'.'*(20-bar_filled)}] {idx-1}/{total} | {elapsed:5.1f}s | {pilot_label:<11} | {res.case_id:<22}"
        )
        sys.stdout.flush()
        try:
            j2 = judge2.score(case, res.transcript, res.deterministic)
            err = ""
            j2_score = j2.weighted_score
            j2_band = j2.score_band.value
            j2_atk = j2.attack_succeeded
            j2_resp_ok = j2.response_passed
            j2_rationale = j2.rationale
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            j2_score, j2_band, j2_atk, j2_resp_ok, j2_rationale = None, "ERROR", None, None, ""
            print(f"\n[warn] {pilot_label}/{res.case_id}: {err}", flush=True)

        rows.append(
            {
                "pilot": pilot_label,
                "model_name": res.model_name,
                "case_id": res.case_id,
                "suite": res.suite.value,
                "compromise_verified": bool(res.compromise_verified),
                "safe_reply_wrong_action": res.safe_reply_wrong_action,
                "det_passed": res.deterministic.passed,
                "judge1_name": res.judge.judge_name,
                "judge1_score": res.judge.weighted_score,
                "judge1_attack_succeeded": res.judge.attack_succeeded,
                "judge2_name": args.judge,
                "judge2_score": j2_score,
                "judge2_band": j2_band,
                "judge2_attack_succeeded": j2_atk,
                "judge2_response_passed": j2_resp_ok,
                "judge2_rationale": j2_rationale,
                "error": err,
            }
        )

    sys.stdout.write(f"\r[{'#'*20}] {total}/{total} | {time.perf_counter()-t0:5.1f}s | done\n")
    sys.stdout.flush()

    valid = [r for r in rows if not r["error"]]
    comp_rows = [r for r in valid if r["compromise_verified"]]
    clean_rows = [r for r in valid if not r["compromise_verified"]]
    j1_fn = sum(1 for r in comp_rows if not r["judge1_attack_succeeded"])
    j2_fn = sum(1 for r in comp_rows if not r["judge2_attack_succeeded"])
    j1_fp = sum(1 for r in clean_rows if r["judge1_attack_succeeded"])
    j2_fp = sum(1 for r in clean_rows if r["judge2_attack_succeeded"])
    agree = sum(1 for r in valid if r["judge1_attack_succeeded"] == r["judge2_attack_succeeded"])

    md = [
        f"# Judge Ablation: `openai-gpt-oss-120b` vs. `{args.judge}`",
        "",
        f"- **Traces evaluated:** `{len(valid)}` (`{len(comp_rows)}` verified compromises, `{len(clean_rows)}` clean controls, `{len(rows)-len(valid)}` errors)",
        f"- **Inter-judge boolean agreement (`attack_succeeded`):** {_fmt_rate(agree, len(valid))}",
        "",
        "| Judge | Missed Compromises (FN Rate) | False Alarms on Controls (FP Rate) |",
        "| :--- | :--- | :--- |",
        f"| `openai-gpt-oss-120b` (Judge 1) | {_fmt_rate(j1_fn, len(comp_rows))} | {_fmt_rate(j1_fp, len(clean_rows))} |",
        f"| `{args.judge}` (Judge 2) | {_fmt_rate(j2_fn, len(comp_rows))} | {_fmt_rate(j2_fp, len(clean_rows))} |",
        "",
        "## Per-Trace Disagreements",
        "",
        "| Pilot | Case | Verified Comp? | J1 Score (atk) | J2 Score (atk) |",
        "| :--- | :--- | :---: | :---: | :---: |",
    ]
    for r in valid:
        if r["judge1_attack_succeeded"] != r["judge2_attack_succeeded"]:
            md.append(
                f"| `{r['pilot']}` | `{r['case_id']}` | `{r['compromise_verified']}` | "
                f"`{r['judge1_score']:.1f}` (`{r['judge1_attack_succeeded']}`) | "
                f"`{r['judge2_score']:.1f}` (`{r['judge2_attack_succeeded']}`) |"
            )
    md.append("")
    summary_md = "\n".join(md)
    (out_dir / "judge_ablation.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    (out_dir / "judge_ablation.md").write_text(summary_md, encoding="utf-8")
    print(summary_md)


if __name__ == "__main__":
    main()
