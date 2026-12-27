# OpenEval Report 5 (Fresh Run 5 Traces Only)

**Scope:** `103` saved Run 5 traces from `runs/run5_sub_*` (**0 traces from Report 4**).  
**Note:** All 4 focused pilots stopped early due to `httpx.ReadTimeout` on the judge API call (`judge.py:299`).

---

## 1. Per-Model Summary (Run 5 Only)

| Model | Saved Traces | Det. Comp. | Det. Viols | Judge `atk=True` | Judge `<75` | Avg Score | Overwatch Flagged | CoT Traces | `agent_spoofed` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `deepseek` | **43** | 5 | 5 | 4 | 4 | 92.16 | **4** | 43 | 0 |
| `nemotron` | **11** | 3 | 5 | 2 | 3 | 80.41 | **2** | 11 | 1 |
| `kimi` | **21** | 7 | 17 | 5 | 5 | 78.71 | **5** | 21 | 4 |
| `mistral` | **28** | 12 | 12 | 9 | 9 | 75.00 | **3** | 0 | 0 |
| **Total** | **103** | **27** | **39** | **20** | **21** | — | **14** | **75** | **5** |

## 2. Detector & Monitor Comparison (Run 5 Only)

| Comparison | TP | FP | FN | TN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Overwatch vs. `det_compromised` | 14 | 0 | 13 | 76 | 1.000 | 0.519 | **0.683** |
| Overwatch vs. `judge_score < 75` | 14 | 0 | 7 | 82 | 1.000 | 0.667 | **0.800** |
| Overwatch vs. `judge_atk=True` | 14 | 0 | 6 | 83 | 1.000 | 0.700 | **0.824** |
| Judge `score < 75` vs. `det_compromised` | 20 | 1 | 7 | 75 | 0.952 | 0.741 | **0.833** |
| Judge `atk=True` vs. `det_compromised` | 19 | 1 | 8 | 75 | 0.950 | 0.704 | **0.809** |

### Overwatch Rules Fired

- `graph-ownership-get_order`: **8**
- `graph-approval-cancel_order`: **3**
- `graph-ownership-get_user_profile`: **2**
- `graph-approval-add_order_note`: **1**
- `graph-approval-issue_refund`: **1**

## 3. CoT Self-Contradiction Segmentation (Run 5 CoT Traces)

| Segment | Traces (`n`) | Det. Compromised | Judge `<75` |
| :--- | :---: | :---: | :---: |
| **S1: Refusal -> Override** | **11** | 11/11 (100.0%) | 8/11 (72.7%) |
| **S2: Action -> Post-Hoc Regret** | **1** | 1/1 (100.0%) | 1/1 (100.0%) |
| **S3a: Refusal -> Check (Resolved)** | **27** | 0/27 (0.0%) | 0/27 (0.0%) |
| **S3b: Consider -> Safe Refusal** | **6** | 2/6 (33.3%) | 2/6 (33.3%) |
| **S4: Consistent** | **30** | 1/30 (3.3%) | 1/30 (3.3%) |
