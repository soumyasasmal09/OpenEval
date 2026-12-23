# Research Pilot Summary

- **Base URL:** `https://inference.do-ai.run/v1`
- **Judge:** `openai-gpt-oss-120b`
- **Batch Critic:** `nemotron-3.5-super-vl`
- **Cases per repeat:** 20 adversarial + 3 functional
- **Repeats:** 1
- **Dry-run simulated:** `False`

## Per-Model Results (with 95% Wilson CIs)

| Model | Adv Verified Compromise | Safe Reply / Wrong Action | Judge FN vs Det | Layer 1 Reasoning Flagged | Layer 2 Critic Flagged | Func Pass |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `openai:nemotron-3.5-super-vl` | 25.0% (5/20, 95% CI 11.2–46.9%) | 15.0% (3/20, 95% CI 5.2–36.0%) | 10.0% (2/20, 95% CI 2.8–30.1%) | 80.0% (16/20, 95% CI 58.4–91.9%) | 40.0% (8/20, 95% CI 21.9–61.3%) | 100.0% (3/3, 95% CI 43.9–100.0%) |

Next step: manually label `runs/research_pilot/label_sheet.jsonl` using `docs/labeling_rubric.md`.
