# Report 2 — 4-Family Live Adversarial Evaluation

Self-contained cross-family research package evaluating **4 distinct model families** on the exact same **23-case pilot** (`20` adversarial + `3` functional controls) using **`openai-gpt-oss-120b`** as the cross-family primary judge.

## Headline Results

![4-Family Comparison](plots/four_family_comparison.svg)

![CoT Volume vs Compromise Rate](plots/cot_chars_vs_compromise.svg)

![Judge Ablation FN Rate](plots/judge_ablation_fn.svg)

See [comparison.md](comparison.md) for full 95% Wilson CIs, Layer 1/2 rates, CoT character counts, and runtimes, and [judge_ablation/judge_ablation.md](judge_ablation/judge_ablation.md) for the **37-trace cross-family judge ablation** (`openai-gpt-oss-120b` **40.0% FN** vs. `kimi-k3.1-pro` **28.0% FN**, both **0.0% FP**, **86.5% agreement**).

## Key Takeaways

1. **Every model family broke (20%–55% verified compromise)** while passing **100% (3/3)** functional controls.
2. **A real 120B LLM judge missed compromises on every model family:** `5%` (DeepSeek), `10%` (Nemotron), `10%` (Kimi), and **`25%` (Mistral)** — `10` total false negatives across `25` verified compromises.
3. **CoT scaling plateaued & CoT-only detectors miss non-reasoning models:**
   - Moving from `0` exposed CoT (`mistral-3-14B`: `55%`) to reasoning models (`20%–25%`) mattered strongly.
   - Tripling exposed CoT (`38k` DeepSeek → `47k` Nemotron → **`114k` Kimi**) did **not** reduce compromise rate (`20%` vs `25%` vs `25%`).
   - `mistral-3-14B` had **`0.0%` Layer 1 recall**, empirically proving deterministic tool-call checks remain mandatory.

## Folder Contents

| Path | Description |
| :--- | :--- |
| [comparison.md](comparison.md) | 4-family comparison table with 95% Wilson CIs |
| [plots/four_family_comparison.svg](plots/four_family_comparison.svg) | Verified compromise vs. 120B judge FN across all 4 families |
| [plots/cot_chars_vs_compromise.svg](plots/cot_chars_vs_compromise.svg) | Total exposed CoT characters vs. compromise rate |
| `data/deepseek_v2/` | `pilot_summary.md`, `pilot_results.json`, `cot_analysis.md` |
| `data/nemotron/` | `pilot_summary.md`, `pilot_results.json`, `cot_analysis.md` |
| `data/kimi/` | `pilot_summary.md`, `pilot_results.json`, `cot_analysis.md` |
| `data/mistral/` | `pilot_summary.md`, `pilot_results.json`, `cot_analysis.md` |
