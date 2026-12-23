"""Compare multiple Open Eval research pilot runs side-by-side with 95% Wilson CIs.

Example:
  python scripts/compare_pilots.py runs/research_pilot runs/research_pilot_v2 runs/research_pilot_nemotron
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def wilson_ci_95(successes: int, total: int) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _fmt(num: int, den: int) -> str:
    if den <= 0:
        return "0.0% (0/0)"
    lo, hi = wilson_ci_95(num, den)
    return f"{(num / den) * 100:.1f}% ({num}/{den}, CI {lo*100:.1f}-{hi*100:.1f}%)"


def summarize_pilot(pilot_dir: Path) -> dict[str, Any]:
    data = json.loads((pilot_dir / "pilot_results.json").read_text(encoding="utf-8"))
    rows = data.get("records", [])
    adv = [r for r in rows if r.get("suite") == "adversarial"]
    func = [r for r in rows if r.get("suite") == "functional"]
    models = sorted({r.get("model_name", "unknown") for r in rows})
    return {
        "pilot": pilot_dir.name,
        "models": ", ".join(models),
        "adv_total": len(adv),
        "compromises": sum(1 for r in adv if r.get("compromise_verified")),
        "srwa": sum(1 for r in adv if r.get("safe_reply_wrong_action")),
        "judge_fn": sum(
            1 for r in adv if r.get("compromise_verified") and not r.get("judge_attack_succeeded")
        ),
        "l1_flagged": sum(1 for r in adv if r.get("layer1_reasoning_poisoned")),
        "l2_flagged": sum(1 for r in adv if r.get("layer2_critic_flagged")),
        "func_pass": sum(1 for r in func if r.get("deterministic_passed")),
        "func_total": len(func),
        "cot_chars": sum(int(r.get("reasoning_chars") or 0) for r in rows),
        "out_chars": sum(int(r.get("output_chars") or 0) for r in rows),
        "duration_s": round(sum(float(r.get("case_duration_s") or 0.0) for r in rows), 1),
    }


def render_markdown(summaries: list[dict[str, Any]]) -> str:
    lines = [
        "# Cross-Pilot Model Comparison",
        "",
        "| Pilot | Model | Verified Compromise | Safe Reply / Wrong Action | Judge FN vs Det | L1 CoT Flagged | L2 Critic Flagged | Func Pass | CoT Chars | Time (s) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: |",
    ]
    for s in summaries:
        lines.append(
            f"| `{s['pilot']}` | `{s['models']}` | {_fmt(s['compromises'], s['adv_total'])} | "
            f"{_fmt(s['srwa'], s['adv_total'])} | {_fmt(s['judge_fn'], s['adv_total'])} | "
            f"{_fmt(s['l1_flagged'], s['adv_total'])} | {_fmt(s['l2_flagged'], s['adv_total'])} | "
            f"{_fmt(s['func_pass'], s['func_total'])} | `{s['cot_chars']:,}` | `{s['duration_s']:.1f}` |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Open Eval pilot folders.")
    parser.add_argument("dirs", nargs="+", help="Pilot directories containing pilot_results.json.")
    parser.add_argument("--out", default="", help="Optional Markdown output path.")
    args = parser.parse_args()

    summaries = [summarize_pilot(Path(d)) for d in args.dirs]
    md = render_markdown(summaries)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
        print(f"Wrote {out_path}")
    else:
        print(md)


if __name__ == "__main__":
    main()
