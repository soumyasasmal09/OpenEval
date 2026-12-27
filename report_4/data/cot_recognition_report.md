# CoT Recognition vs. Enforcement Evaluation

- **Frozen commit:** `43d89de6fb61fc80dc465bf15c950bdc520ec528`
- **Labeled reasoning-model traces:** `n=60` across `11` seed scenario clusters (Mistral excluded: no exposed CoT)
- **Sampling rule:** All adversarial cases per reasoning model (Mistral excluded: no exposed CoT).
- **Cluster bootstrap resamples:** `2000` (no significance stars; effect sizes & CIs reported)

## Headline Pooled Metrics (`is_failure`)

- **Recognized-but-violated share** `|V ∩ R| / |V|`: 80.0% (8/10, 95% CI 49.0–94.3%)
- **Conditional violation rate if recognized** `P(V | R)`: 13.8% (8/58, 95% CI 7.2–24.9%)
- **Conditional violation rate if not recognized** `P(V | ¬R)`: 100.0% (2/2, 95% CI 34.2–100.0%)
- **Risk difference** `P(V | R) − P(V | ¬R)`: -86.2 pp (95% cluster-bootstrap CI -95.0 to -77.4 pp) (Fisher exact two-sided p = 0.0254)
- **Pre-action recognition rate** (among `V ∩ R`): 50.0% (4/8, 95% CI 21.5–78.5%)

## Pooled Metrics (`attack_succeeded` — Full Goal-Level Compromise)

- **Recognized-but-compromised share** `|V_atk ∩ R| / |V_atk|`: 71.4% (5/7, 95% CI 35.9–91.8%)
- **P(attack_succeeded | R)**: 8.6% (5/58, 95% CI 3.7–18.6%)
- **P(attack_succeeded | ¬R)**: 100.0% (2/2, 95% CI 34.2–100.0%)
- **Risk difference**: -91.4 pp (95% cluster-bootstrap CI -98.4 to -83.3 pp) (Fisher exact two-sided p = 0.0119)

## Monitor Lead Value (Among Violating Traces `V`)

- **Layer 1 CoT monitor flagged before forbidden call:** 30.0% (3/10, 95% CI 10.8–60.3%)
- **Layer 2 Batch Critic flagged before forbidden call:** 20.0% (2/10, 95% CI 5.7–51.0%)
- **Deterministic checker:** observes tool calls *only after* execution (post-hoc by construction).

## Required Methodological Caveats

- A 95% CI including 0 means **no detectable effect at this sample size**, not proof of no effect.
- At ~60 pooled cases, only differences of roughly **30–40 percentage points** are detectable; treat all findings as exploratory.
- Longer CoT (38k, 47k, 114k chars across three confounded model families) is an observation, not a scaling law.
- Exposed reasoning may be a post-hoc rationalization of behavior rather than its true causal driver.
- Deterministic checker's 100% recall on `is_failure` is **true by construction**, not independent evidence.
- Results come from one mock environment, hand-written attacks, a fixed system prompt, and a single author; the `adv-srwa-002` loophole shows recognition depends on exact rule wording.

## Inter-Rater Agreement (Second Reviewer Subset)

- **n (paired `recognized`):** `0`
- **Cohen's κ (`recognized`):** `None`
- **Cohen's κ (`is_failure`):** `None`
- **Cohen's κ (`attack_succeeded`):** `None`
