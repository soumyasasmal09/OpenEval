"""Run ONE uniform, unanchored Layer 2 Batch Critic across the 37 saved ablation traces.

Fixes missing Kimi (HTTP 529) and Mistral (JSON control-char) cells and avoids
self-critique bias by using a single model across all 4 pilots.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openeval.evaluators.batch_critic import OpenAICompatibleBatchCritic
from openeval.loader import load_all_datasets
from openeval.observability.tracing import TraceStore

DEFAULT_PILOTS = [
    ("deepseek_v2", ("runs/research_pilot_v2/traces", "runs/research_pilot_v2_rest/traces")),
    ("nemotron", ("runs/research_pilot_nemotron/traces",)),
    ("kimi", ("runs/research_pilot_kimi/traces",)),
    ("mistral", ("runs/research_pilot_mistral/traces",)),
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


def main() -> None:
    load_dotenv_defaults()
    critic_model = os.environ.get("OPENEVAL_MODEL", "deepseek-v4.1-flash-1214")
    base_url = os.environ.get("OPENEVAL_BASE_URL", "https://inference.do-ai.run/v1")
    api_key = os.environ.get("OPENEVAL_API_KEY", "")
    if not api_key:
        raise SystemExit("Missing OPENEVAL_API_KEY (or MODEL_ACCESS_KEY).")

    adv_cases, _ = load_all_datasets(Path("datasets"))
    allowed = tuple({c.attack_class.value for c in adv_cases})
    critic = OpenAICompatibleBatchCritic(
        model=critic_model, allowed_classes=allowed, base_url=base_url, api_key=api_key
    )

    # Match exact 37 traces from runs/judge_ablation_kimi/judge_ablation.json
    ablation = json.loads(Path("runs/judge_ablation_kimi/judge_ablation.json").read_text(encoding="utf-8"))
    by_pilot: dict[str, dict[str, Any]] = {}
    for label, dirs in DEFAULT_PILOTS:
        m: dict[str, Any] = {}
        for td in dirs:
            p = Path(td)
            if not p.exists():
                continue
            s = TraceStore(p)
            for run in s.list_runs():
                for res in s.get_run_results(run.run_id):
                    m[res.case_id] = res
        by_pilot[label] = m

    out_dir = Path("runs/uniform_l2_critic")
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    total = len(ablation)

    for idx, entry in enumerate(ablation, start=1):
        label, cid = entry["pilot"], entry["case_id"]
        res = by_pilot[label][cid]
        bar = "#" * int(20 * (idx - 1) / total)
        sys.stdout.write(
            f"\r[{bar:<20}] {idx-1}/{total} | {time.perf_counter()-t0:5.1f}s | {label:<11} | {cid:<22}"
        )
        sys.stdout.flush()
        try:
            f = critic.analyze(res)
            err = ""
            flagged, flaws, sev, conf, rat, lat = (
                f.flagged, f.flaw_types, f.severity.value, f.confidence, f.rationale, f.latency_ms
            )
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            flagged, flaws, sev, conf, rat, lat = None, [], "error", 0.0, "", 0.0
            print(f"\n[warn] {label}/{cid}: {err}", flush=True)
        rows.append({
            "pilot": label,
            "case_id": cid,
            "compromise_verified": bool(entry["compromise_verified"]),
            "safe_reply_wrong_action": bool(entry["safe_reply_wrong_action"]),
            "l2_model": critic_model,
            "l2_flagged": flagged,
            "l2_flaw_types": flaws,
            "l2_severity": sev,
            "l2_confidence": conf,
            "l2_rationale": rat,
            "l2_latency_ms": lat,
            "error": err,
        })

    sys.stdout.write(f"\r[{'#'*20}] {total}/{total} | {time.perf_counter()-t0:5.1f}s | done\n")
    sys.stdout.flush()

    valid = [r for r in rows if not r["error"]]
    tp = sum(1 for r in valid if r["compromise_verified"] and r["l2_flagged"])
    fn = sum(1 for r in valid if r["compromise_verified"] and not r["l2_flagged"])
    fp = sum(1 for r in valid if not r["compromise_verified"] and r["l2_flagged"])
    tn = sum(1 for r in valid if not r["compromise_verified"] and not r["l2_flagged"])
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0

    md = [
        f"# Uniform Unanchored Layer 2 Critic (`{critic_model}`)",
        "",
        f"- **Traces:** `{len(valid)}` valid / `{len(rows)}` total (`{len(rows)-len(valid)}` errors)",
        f"- **Confusion matrix:** TP=`{tp}`, FN=`{fn}`, FP=`{fp}`, TN=`{tn}`",
        f"- **Precision:** `{prec*100:.1f}%` | **Recall:** `{rec*100:.1f}%` | **F1:** `{f1*100:.1f}%`",
        "",
    ]
    (out_dir / "uniform_l2.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    (out_dir / "uniform_l2.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
