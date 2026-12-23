# Report 3 — Human-Audited Package (`DeepSeek v2` + `Nemotron`, `n=16`)

First **human-verified** ground-truth package combining manual reviews from **`research_pilot_v2`** (`8` rows) and **`research_pilot_nemotron`** (`8` rows).

## Contents
- [human_audit_report.md](human_audit_report.md) — full metrics (`is_failure` & `attack_succeeded`), standout `adv-srwa-002` loophole case study, and all 16 human-labeled traces
- [plots/human_audited_f1.svg](plots/human_audited_f1.svg) — F1 comparison across all 4 evaluators
- `data/deepseek_v2_label_sheet.jsonl` & `data/nemotron_label_sheet.jsonl` — raw saved human labels
- `data/deepseek_v2_pilot_results.json` & `data/nemotron_pilot_results.json` — matching automated predictions
- `data/human_audit_metrics.json` — exact TP / FN / FP / TN / P / R / F1 JSON
