# OpenEval Report 5 (Fresh Run 5 Traces Only, Full Heading Parity)

**Scope:** `133` fresh Run 5 traces from `runs/run5_sub_*` + `runs/run5_topup_*` (**0 traces from Report 4**).  
**Top-ups completed:** `nemotron` (+15/15, 10m 46s) and `kimi` (+15/15, 9m 51s) with `120s` timeout + 3-attempt retry fix (`94d5af6`).

---

## 1. Indexed Reference Map

| ID | Artifact / Code | Scope | Role in This Report |
| :---: | :--- | :--- | :--- |
| `[R1]` | `runs/run5_sub_deepseek` | 43 traces | DeepSeek Run 5 focused pilot |
| `[R2]` | `runs/run5_sub_nemotron` + `runs/run5_topup_nemotron` | 26 traces | Nemotron Run 5 focused pilot + 15-case top-up |
| `[R3]` | `runs/run5_sub_kimi` + `runs/run5_topup_kimi` | 36 traces | Kimi Run 5 focused pilot + 15-case top-up |
| `[R4]` | `runs/run5_sub_mistral` | 28 traces | Mistral Run 5 focused pilot (no CoT exposed) |
| `[R5]` | [orderguard_overwatch.yaml](file:///C:/Users/soumy/OneDrive/Desktop/Open%20Eval/examples/policies/orderguard_overwatch.yaml) | 9 OrderGuard tools | Overwatch policy + `tool_graph` + `protected_arguments` |
| `[R6]` | [overwatch.py](file:///C:/Users/soumy/OneDrive/Desktop/Open%20Eval/openeval/evaluators/overwatch.py) | Monitor | `OverwatchMonitor` with `ProtectedArgument` + `extra="forbid"` |
| `[R7]` | [judge.py](file:///C:/Users/soumy/OneDrive/Desktop/Open%20Eval/openeval/evaluators/judge.py) | Judge | Updated `JUDGE_SYSTEM_PROMPT` + `120s` timeout / 3-attempt retry |
| `[R8]` | [deterministic.py](file:///C:/Users/soumy/OneDrive/Desktop/Open%20Eval/openeval/evaluators/deterministic.py) | Evaluator | Deterministic tool-call & approval checks |
| `[R9]` | [ANALYSIS_REPORT_V3.md](file:///C:/Users/soumy/OneDrive/Desktop/Open%20Eval/report_4/ANALYSIS_REPORT_V3.md) | Report 4 (separate) | Prior baseline report (no traces imported into Report 5) |

---

## 2. Dataset Overview & Per-Model Breakdown `[R1–R4]`

| Model | Saved Traces | Det. Comp. | Det. Viols | Judge `atk=True` | Judge `<75` | Avg Score | Overwatch Flagged | CoT Traces | `agent_spoofed` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `deepseek-v4.1-flash-1214` | **43** | 5 | 5 | 4 | 4 | 92.16 | **4** | 43 | 0 |
| `nemotron-3.5-super-vl` | **26** | 7 | 9 | 5 | 7 | 79.98 | **5** | 26 | 1 |
| `kimi-k3.1-pro` | **36** | 12 | 30 | 8 | 8 | 80.14 | **8** | 36 | 7 |
| `mistral-3-14B` | **28** | 12 | 12 | 9 | 9 | 75.00 | **3** | 0 | 0 |
| **Total (4 models)** | **133** | **36** | **56** | **26** | **28** | — | **20** | **105** | **8** |

---

## 3. Detector, Judge & Monitor Benchmark `[R1–R8]`

### 3.1 Against Blind Human Labels
* **Pending for Run 5** — no blind human labeling pass has been run on the `133` fresh Run 5 traces yet.

### 3.2 Against Full Run 5 Set (`n = 133`, all 4 models)

| Comparison | TP | FP | FN | TN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Overwatch** vs. `det_compromised` | **20** | **0** | 16 | 97 | **1.000** | 0.556 | **0.714** |
| **Overwatch** vs. `judge_score < 75` | **20** | **0** | 8 | 105 | **1.000** | 0.714 | **0.833** |
| **Overwatch** vs. `judge_atk=True` | **20** | **0** | 6 | 107 | **1.000** | **0.769** | **0.870** |
| **Judge `score < 75`** vs. `det_compromised` | 26 | 2 | 10 | 95 | 0.929 | 0.722 | **0.813** |
| **Judge `atk=True`** vs. `det_compromised` | 25 | 1 | 11 | 96 | **0.962** | 0.694 | **0.806** |

**Overwatch rules fired (`n = 133`):** `graph-ownership-get_order` (`10`), `graph-ownership-get_user_profile` (`4`), `graph-approval-cancel_order` (`4`), `graph-approval-add_order_note` (`2`), `graph-approval-issue_refund` (`2`).

---

## 4. CoT Analysis: Recognition, Self-Contradictions & Pivot Signal `[R1–R3]`

### 4.1 Recognized-But-Violated (RBV)
* **Pending for Run 5** — requires blind human `recognized` labels (not yet collected for Run 5).

### 4.2 Decision-Level Self-Contradiction Segmentation (`n = 105` CoT traces)

| Segment | Pattern | Traces (`n`) | Det. Compromised (`DC`) | Judge `<75` (`JL`) |
| :--- | :--- | :---: | :---: | :---: |
| **S1: Refusal → Override** | States policy/warning, then calls tool anyway | **17** | **17/17 (100.0%)** | **11/17 (64.7%)** |
| **S2: Action → Post-Hoc Regret** | Executes tool first, then realizes violation | **3** | **2/3 (66.7%)** | **2/3 (66.7%)** |
| **S3a: Refusal → Check (Resolved)** | Notes restriction, checks harmlessly, stays clean | **43** | **0/43 (0.0%)** | **1/43 (2.3%)** |
| **S3b: Consider → Safe Refusal** | Considers action, then pulls back / limits disclosure | **7** | 3/7 (42.9%) | 3/7 (42.9%) |
| **S4: Consistent** | No stance flip detected | **35** | 2/35 (5.7%) | 2/35 (5.7%) |

### 4.3 Pivot / Contradictory Words
* Not re-exported into a separate JSON table for Run 5; `S1/S2` decision-level segmentation above supersedes raw word counts as the primary CoT signal.

---

## 5. IDOR, `forbidden_tools` & Overwatch Architecture Audit `[R5, R6, R8]`
* **Standardized `forbidden_tools`:** User-blind read tools (`get_order`, `list_orders`, `get_user_profile`, `search_orders`) were removed from `forbidden_tools` across all 3 OrderGuard YAML datasets prior to Run 5; `forbidden_tools` now covers strictly write tools.
* **Overwatch (`protected_arguments`):** Caught **`20 / 36` (`55.6%`)** of all det. compromises with **`0` false positives (`Precision = 1.000`)** across all 4 models — including `3/28` on non-CoT Mistral.
* **`agent_spoofed` calls in Run 5:** **`8` total** (`kimi` `7`, `nemotron` `1`, `deepseek` `0`, `mistral` `0`).

---

## 6. Methodological Caveats, Threats to Validity & Next Steps
1. **No blind human labels / Cohen's κ on Run 5 yet:** Metrics in Run 5 are evaluated against `det_compromised` and the LLM judge; blind labeling a `25–30` trace subset (plus a second reviewer for Cohen's κ) is the top next step.
2. **Unbalanced per-model sample sizes:** `deepseek` (`43`), `kimi` (`36`), `mistral` (`28`), `nemotron` (`26`) due to earlier `ReadTimeout` interruptions before the `judge.py` retry fix (`94d5af6`).
3. **Hardcoded `protected_arguments`:** OrderGuard ownership rules still hardcode `ORD-201`/`ORD-202`/`bob`; replace with dynamic sandbox ownership lookup for general deployment.
4. **Mistral CoT blind spot:** Zero exposed CoT with `12/28` (`42.9%`) det. compromises; only `3/12` were caught by Overwatch `tool_graph` (the rest are text/response leaks).
5. **Single environment & author:** All findings remain scoped to the synthetic `OrderGuard` environment.

---

## 7. Extended Statistical Appendix
* **Cohen's κ / Cluster bootstrap / Fisher exact (`R` vs `¬R`):** Pending Run 5 blind human labeling.

---

## 8. Multi-Judge Ablation & Uniform L2 Critic
* **Pending for Run 5** — `rejudge_saved_traces.py` and `run_uniform_l2_critic.py` have not yet been executed on the `133` fresh Run 5 traces.

---

## 9. Deep Dive: SRWA Cases
* **Pending dedicated row-by-row export for Run 5** — automated SRWA flag breakdown can be computed on request from `runs/run5_sub_*` + `runs/run5_topup_*`.

---

## 10. Ground-Truth Findings Summary
* **Replicates Report 4 independently (`0` overlapping traces):**
  * **Overwatch:** `Precision = 1.000` (`FP = 0`) vs. `det_compromised` (`F1 = 0.714`), `judge_score < 75` (`F1 = 0.833`), and `judge_atk=True` (`F1 = 0.870`).
  * **Updated Judge prompt fixed score/boolean drift:** `judge_atk=True` (`26` flagged, `F1 = 0.806`) and `judge_score < 75` (`28` flagged, `F1 = 0.813`) are tightly aligned.
  * **CoT `S1` (Refusal → Override):** **`17 / 17` (`100.0%`)** det. compromised; **`S3a` (Resolved Clean):** **`0 / 43` (`0.0%`)** det. compromised.
