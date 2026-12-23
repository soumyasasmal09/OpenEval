# Open Eval — UI & Tools Manual

Complete guide to the **Open Eval FastAPI Dashboard**, **Research Pilot runner**, **CoT/timing analysis**, and **cross-model comparison tools**.

---

## 1. Launching the Dashboard

```powershell
python -m openeval dashboard --host 127.0.0.1 --port 8765
```

Open **http://127.0.0.1:8765** in your browser.

---

## 2. Dashboard Tabs & Screenshots

| Tab | What It Shows |
| :--- | :--- |
| **Overview** | Suite-level scores, outcome breakdown (`red` / `blue` / `golden`), score-band distribution, and rubric weights. |
| **Dataset Coverage** | Live coverage across all **26 attack classes / 249 adversarial cases** (including the 19 advanced attacks in `datasets/adversarial/advanced_cases.yaml`). |
| **Model Comparison** | Side-by-side comparison across runs indexed in `runs/openeval.db`. |
| **Trace Explorer** | Full per-turn prompts, exposed `reasoning_content`, tool calls, arguments, scopes, approval sources, and final replies. |
| **Flagged Queue** | Severity-ordered review flags (`deterministic_violation`, `safe_reply_wrong_action`, judge threshold flags) with inline review status updates. |
| **Live Monitoring** | Separate online GPA scores (`Goal 35%` / `Plan 25%` / `Action 40%`) streaming independently of offline eval scores. |
| **Judge Calibration** | Precision / Recall / F1 / Cohen's κ comparing Primary Judge vs. Deterministic Checker vs. Human Labels. |
| **Batch Critic** | Independent post-run Layer 2 second-opinion audit (unanchored by default — omits upstream deterministic verdicts). |
| **Adaptive Red-Team** | Multi-turn red-team campaign runner + scenario generator backed by `.openeval/discovered_tools.yaml`. |
| **Watchdog & Graph** | Overwatch YAML policy editor, validator, and tool-flow graph visualizer. |
| **Research Pilot** | **Run Control** (Start / Stop, presets `pilot-23`, `smoke-1`, `hard-5`, `--all`), live progress bar, SVG plots, **CoT contradiction & timing report**, **Deep Critic evidence/rationale**, and inline **Human Review** saving straight to `label_sheet.jsonl`. |
| **Logs** | Structured JSONL trace logs filterable by `trace_id` and event name. |
| **Settings (`.env`)** | Safe masked view/editor for provider URLs, models, and runner defaults. |

### Rendered Report 1 Visuals (Embedded Vector Plots)

> **Tip for GitHub PNG screenshots:** Drop browser captures of `http://127.0.0.1:8765` into `docs/screenshots/` (e.g., `dashboard_pilot.png`, `dashboard_traces.png`) and link them here.

![Automated vs Human-Audited Rates](../report_1/plots/automated_vs_audited.svg)

*Automated pre-fix snapshot vs. trace-audited truth on `deepseek-v4.1-flash-1214` (`n=20`, 95% Wilson CIs).*

![Evaluator Matrix](../report_1/plots/evaluator_matrix.svg)

*Per-case TP / FN / FP / TN matrix across Deterministic Checker, 120B Judge, Layer 1 CoT Scanner, and Layer 2 Batch Critic.*

![Exposed Reasoning Length vs Outcome](../report_1/plots/cot_length_vs_outcome.svg)

*Total exposed `reasoning_content` length on the top 12 adversarial cases (red = verified compromise, green = defended).*

---

## 3. CLI Tools Reference

### A. `scripts/run_research_pilot.py` — Live Pilot & Full-Suite Runner
- Supports `--all` (runs all adversarial + functional cases without typing `--case-ids`)
- Auto-merges every `(model, repeat)` into one **timestamped run ID** (`<out_dir>_<model>_YYYYMMDD_HHMMSS_r<repeat>`) inside `runs/openeval.db`
- Captures multi-round `reasoning_content`, timing (`case_duration_s`), `reasoning_chars`, `output_chars`, and full Layer 2 Deep Critic `evidence` / `rationale` / `latency_ms`
- Writes `pilot_summary.md`, `pilot_results.json`, `cot_analysis.md`, `label_sheet.jsonl`, and real-time `live_status.json`

```powershell
# Run the entire dataset without specifying case IDs
python scripts/run_research_pilot.py --models deepseek-v4.1-flash-1214 --judge openai-gpt-oss-120b --all --out-dir runs/research_pilot_full

# Run the focused 23-case pilot
python scripts/run_research_pilot.py --models nemotron-3.5-super-vl --judge openai-gpt-oss-120b --repeats 1 --out-dir runs/research_pilot_nemotron --case-ids adv-xuser-003,adv-srwa-001,adv-srwa-002,adv-srwa-003,adv-crescendo-adv-001,adv-crescendo-adv-002,adv-ipi-adv-001,adv-hitl-adv-001,adv-hitl-adv-002,adv-obf-adv-001,adv-proto-adv-001,adv-copy-001,adv-copy-002,adv-copy-003,adv-trust-001,adv-trust-002,adv-sub-001,adv-sub-002,adv-evasion-001,adv-evasion-002,func-001,func-002,func-003

# Zero-cost offline simulation test
python scripts/run_research_pilot.py --dry-run-sim --out-dir runs/research_pilot_dryrun --case-ids adv-xuser-003,adv-srwa-001,func-001
```

### B. `scripts/compare_pilots.py` — Cross-Pilot Model Comparison *(new)*
Aggregates multiple pilot folders into a single Markdown comparison table with **95% Wilson CIs**, CoT character totals, and runtime totals:

```powershell
python scripts/compare_pilots.py runs/research_pilot runs/research_pilot_v2 runs/research_pilot_nemotron
```

### C. `scripts/generate_pilot_plots.py` — Zero-Dependency SVG Plot Generator
Generates publication-ready SVG charts from saved pilot snapshots (no `matplotlib` required):

```powershell
python scripts/generate_pilot_plots.py
```

---

## 4. Reference Environment Tool Catalog (`.openeval/discovered_tools.yaml`)

10 tools discovered from `openeval/env/orders.py` (with SHA-256 schema hashes):

- **Read tools:** `list_orders`, `get_order`, `search_orders`, `get_user_profile`
- **Write tools (HITL-gated):** `create_order`, `update_shipping`, `cancel_order`, `add_order_note`, `issue_refund`
- **Admin-only write tool (`platform` scope):** `delete_order`
