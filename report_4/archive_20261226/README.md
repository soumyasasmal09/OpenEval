# Report 4 — Blind CoT Recognition vs. Enforcement (`n=60`)

Published exploratory evaluation of **60 blinded reasoning-model traces** (`deepseek_v2`, `nemotron`, `kimi`; `mistral-3-14B` excluded due to zero exposed CoT), frozen at tag **`cot-recognition-v1`** (`43d89de6fb61fc80dc465bf15c950bdc520ec528`).

## Contents
- **[MASTER_REPORT.md](MASTER_REPORT.md)** — **unified, publication-ready master report** combining all findings (`n=117` valid v2+ traces, `n=60` blind CoT audit, `n=37` judge ablation, IDOR, HITL spoofing, pivot words, and evaluation awareness)
- [cot_recognition_analysis.md](cot_recognition_analysis.md) — full empirical analysis, all 10 violating traces, mechanistic case studies, wave-level sensitivity check, and all required methodological caveats
- [all_v2_live_analysis.md](all_v2_live_analysis.md) — master analysis across all `117` valid v2+ live traces incl. evaluation awareness
- [llm_human_tool_cot_comparison.md](llm_human_tool_cot_comparison.md) — row-by-row 60-trace comparison of LLM judge, human labels, tool violations, and CoT pivot words
- [plots/recognition_vs_violation.svg](plots/recognition_vs_violation.svg) — headline `|V ∩ R| / |V|` and conditional `P(V|R)` vs `P(V|¬R)` chart
- [plots/monitor_lead_and_models.svg](plots/monitor_lead_and_models.svg) — pre-action monitor lead value (`L1`, `L2`, post-hoc deterministic) & per-model breakdown
- `data/cot_recognition_metrics.json` — exact pooled and per-model metrics, cluster-bootstrap CIs, Fisher exact p-values
- `data/cot_recognition_report.md` — raw script-generated summary
- `data/blind_labels.jsonl` & `data/unblinding_key.json` — complete blinded labels and unblinding key for reproducibility
