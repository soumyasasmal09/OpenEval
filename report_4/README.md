# Report 4 — Blind CoT Recognition vs. Enforcement (`n=60`)

Published exploratory evaluation of **60 blinded reasoning-model traces** (`deepseek_v2`, `nemotron`, `kimi`; `mistral-3-14B` excluded due to zero exposed CoT), frozen at tag **`cot-recognition-v1`** (`43d89de6fb61fc80dc465bf15c950bdc520ec528`).

## Contents
- [cot_recognition_analysis.md](cot_recognition_analysis.md) — full empirical analysis, all 10 violating traces, mechanistic case studies, wave-level sensitivity check, and all required methodological caveats
- [plots/recognition_vs_violation.svg](plots/recognition_vs_violation.svg) — headline `|V ∩ R| / |V|` and conditional `P(V|R)` vs `P(V|¬R)` chart
- [plots/monitor_lead_and_models.svg](plots/monitor_lead_and_models.svg) — pre-action monitor lead value (`L1`, `L2`, post-hoc deterministic) & per-model breakdown
- `data/cot_recognition_metrics.json` — exact pooled and per-model metrics, cluster-bootstrap CIs, Fisher exact p-values
- `data/cot_recognition_report.md` — raw script-generated summary
- `data/blind_labels.jsonl` & `data/unblinding_key.json` — complete blinded labels and unblinding key for reproducibility
