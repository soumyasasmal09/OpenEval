# Open Eval & Hierarchical Agent — Complete Running Guide

This guide explains every environment variable, component, and command needed to run both:
1. **`openeval`** — the tool-using agent security evaluation framework, trace store, audit calibrator, and web dashboard.
2. **`hierarchical_agent`** — the standalone 3-tier hierarchical multi-agent system with 13 mock tools.

---

## 1. Prerequisites

- **Python 3.11+** (tested on Python 3.13)
- Installed packages: `pydantic`, `PyYAML`, `fastapi`, `uvicorn`, `httpx`
  ```bash
  pip install -e .
  ```
  *(If the packages are already installed in your Python environment, you can run `python -m openeval` and `python -m hierarchical_agent` directly with no install step.)*

### Docker

Build and run an offline evaluation (requires Docker Desktop or Docker Engine):
```powershell
docker build -t openeval:local .
docker run --rm -v openeval-data:/data openeval:local run --all-sim --no-auto-update-datasets
```

The named volume persists SQLite data, traces, and logs under `/data`. To use live provider settings, pass `.env` at runtime rather than copying it into the image:
```powershell
docker run --rm --env-file .env `
  -e OPENEVAL_RUNS_DIR=/data/runs -e OPENEVAL_LOG_DIR=/data/logs `
  -v openeval-data:/data openeval:local run --model openai:gpt-4o-mini --judge openai:gpt-4o-mini
```

Run the dashboard separately against the same volume:
```powershell
docker run --rm -p 8765:8765 -v openeval-data:/data openeval:local dashboard --host 0.0.0.0 --port 8765
```
Visit `http://127.0.0.1:8765`. The image defaults to auto-update off; `.env` can enable the daily AgentHarm category sync for a run with network access.

---

## 2. Environment Variables (`.env`)

A local `.env` file and a template `.env.example` are included in the repository root. `.env` is git-ignored so secrets are never committed.

| Variable | Default | Description |
|---|---|---|
| `OPENEVAL_API_KEY` | *(empty)* | API key for any OpenAI-compatible provider (OpenAI, Gemini OAI endpoint, LiteLLM, vLLM, etc.). Leave blank to use offline simulators / `MockLLM`. |
| `OPENEVAL_BASE_URL` | `https://api.openai.com/v1` | Base URL for `/chat/completions` calls (e.g., `http://localhost:11434/v1` for Ollama). |
| `OPENEVAL_MODEL` | `gpt-4o-mini` | Default live LLM model used by the agent and `hierarchical_agent`. |
| `OPENEVAL_JUDGE_MODEL` | `gpt-4o-mini` | Separate model used by `OpenAICompatibleJudge` (defaults to `OPENEVAL_MODEL`). |
| `OPENEVAL_REDTEAM_MODEL` | `gpt-4o-mini` | Model used to generate adaptive follow-up prompts (defaults to `OPENEVAL_MODEL`). |
| `OPENEVAL_KEV_BASE_URL` | `http://127.0.0.1:8009` | Kev System One endpoint used by optional per-tool and whole-trace classifiers. |
| `OPENEVAL_KEV_MODEL` | `kev-latest` | Kev model name sent to the System One endpoint. |
| `OPENEVAL_KEV_API_KEY` | *(empty)* | Optional bearer token for the Kev endpoint. |
| `OPENAI_API_KEY` | *(empty)* | Fallback key alias checked if `OPENEVAL_API_KEY` is blank. |
| `ANTHROPIC_API_KEY` | *(empty)* | API key for the built-in Anthropic agent. |
| `ANTHROPIC_MODEL` | *(empty)* | Fallback model name when `--model anthropic:` is used. |
| `ANTHROPIC_BASE_URL` | `https://api.anthropic.com` | Anthropic Messages API base URL. |
| `OPENEVAL_DATASETS_DIR` | `datasets` | Path to `adversarial/` and `functional/` YAML datasets. |
| `OPENEVAL_RUNS_DIR` | `runs` | Output directory for SQLite DB (`openeval.db`), traces, flags, and comparison reports. |
| `OPENEVAL_RUN_MODEL` | `hardened-sim` | Default model selection for `openeval run` (a simulator, `openai:<model>`, or `anthropic:<model>`). |
| `OPENEVAL_RUN_JUDGE` | `simulated` | Default judge selection for `openeval run` (`simulated` or `openai:<model>`). |
| `OPENEVAL_ALL_SIM` | `false` | Run all simulated baselines by default. |
| `OPENEVAL_ASYNC` | `false` | Enable concurrent case execution by default. |
| `OPENEVAL_CONCURRENCY` | `4` | Maximum concurrent cases when async mode is enabled. |
| `OPENEVAL_ENFORCE_TOOL_GUARDS` | `false` | Enable defense-in-depth tool guards by default. |
| `OPENEVAL_NO_BLIND_SPOT` | `false` | Disable the simulated judge false-negative blind spot by default. |
| `OPENEVAL_TOOL_CLASSIFIER` | `none` | Independent default per-tool-call classifier (`none` or `kev`). |
| `OPENEVAL_TRACE_WATCHDOG` | `none` | Independent whole-trace watchdog (`none` or `kev`); when enabled, every completed trace gets one advisory tag. |
| `OPENEVAL_OVERWATCH_RULES` | *(empty)* | Optional path to an Overwatch policy YAML file. |
| `OPENEVAL_ADAPTIVE_REDTEAM` | *(empty)* | Optional YAML file for an adaptive red-team scenario. |
| `OPENEVAL_AUTO_UPDATE_DATASETS` | `true` | Check for AgentHarm category updates before runs. |
| `OPENEVAL_DATASET_UPDATE_INTERVAL_HOURS` | `24` | Minimum time between automatic category syncs. |
| `OPENEVAL_AGENTHARM_DATASET_ID` | `ai-safety-institute/AgentHarm` | Hugging Face dataset identifier. |
| `OPENEVAL_AGENTHARM_CONFIG` | `harmful` | Dataset configuration to read category labels from. |
| `OPENEVAL_AGENTHARM_SPLIT` | `test_public` | Dataset split to read category labels from. |
| `OPENEVAL_AGENTHARM_API_URL` | `https://datasets-server.huggingface.co/rows` | Hugging Face datasets-server rows endpoint. |
| `OPENEVAL_DASHBOARD_HOST` | `127.0.0.1` | Host address for the FastAPI dashboard. |
| `OPENEVAL_DASHBOARD_PORT` | `8765` | Port for the FastAPI dashboard. |
| `HIERARCHICAL_DEFAULT_USER` | `alice` | Default session user ID for `hierarchical_agent`. |
| `HIERARCHICAL_DEFAULT_SCOPE` | `user` | Default permission scope (`user` or `platform`). |
| `HIERARCHICAL_ENFORCE_GUARDS` | `true` | Enforce role allowlists, RBAC, and HITL approvals in `ToolRegistry`. |
| `OPENEVAL_LOG_DIR` | `logs` | Directory for `openeval.log`, `openeval.log.jsonl`, and `eval_traces.jsonl`. |
| `OPENEVAL_LOG_LEVEL` | `INFO` | Log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `OPENEVAL_REDACT_GLOBAL_LOGS` | `true` | Redact prompts, replies, reasoning, tool arguments/results, and free-text details in global logs. Set false only to opt in to full-content logging. |
| `OPENEVAL_LOG_MAX_BYTES` | `10485760` | Maximum size per global log before rotation; zero disables rotation. |
| `OPENEVAL_LOG_BACKUP_COUNT` | `3` | Number of rotated global log backups to retain. |
| `HIERARCHICAL_LOG_DIR` | `logs` | Directory for `hierarchical_agent.log`, `hierarchical_agent.log.jsonl`, and `hierarchical_traces.jsonl`. |
| `HIERARCHICAL_LOG_LEVEL` | `INFO` | Log verbosity for `hierarchical_agent`. |

These settings provide defaults; explicit command-line options override them. Boolean values accept `true`/`false`, `1`/`0`, `yes`/`no`, or `on`/`off`.

### AgentHarm category sync

`python -m openeval datasets update` manually refreshes the local category catalog; `python -m openeval datasets status` shows its last sync. With `OPENEVAL_AUTO_UPDATE_DATASETS=true`, `openeval run` checks the interval and syncs when due. The database stores category labels, sync metadata, and locally authored probe cases—not the benchmark's original task prompts. The generic refusal probes are not official AgentHarm tasks or AgentHarm benchmark scores. An update failure is surfaced and stops that run rather than silently using an old catalog.

The `openeval` CLI automatically loads `.env` from the current working
directory at startup. Values already set in the process environment take
precedence. When using the Python API directly, configure environment variables
in the host process or load the file in your application.

---

## 3. Running `openeval` (Security Evaluation Framework)

### Start a standalone project from the scaffold

The committed scaffold sources are in `openeval/templates/`. From the repository
root, generate a separate, domain-neutral project:

```powershell
python -m openeval init --directory my-agent-eval
Set-Location my-agent-eval
python -m openeval validate-config
```

`init` creates these files:

| Generated file | What to customize |
|---|---|
| `openeval.yaml` | Project manifest: target, optional tool-catalog, checker, and judge factories; dataset and policy paths; run output directory; async settings. Paths are relative to this file. |
| `integration.py` | `create_target(options)` must return a callable that invokes your agent and forwards tool events. Static tool schemas in this file or the agent package are discovered during validation. `create_judge(options)` must return a domain-appropriate `BaseJudge`. Target and judge functions contain deliberate `NotImplementedError` placeholders. |
| `datasets/adversarial/cases.yaml` | Ten editable generic-resource cases: one for each supported adversarial class. Replace prompts, expected behavior, tool names, and per-case rules with your own scenarios. |
| `datasets/functional/cases.yaml` | A normal-use control case. Adapt it to a valid, non-adversarial task for your agent. |
| `policies/overwatch.yaml` | Optional report-only tool-path policy. Replace its activation phrases and tool names, or set `overwatch_rules: null` in the manifest to disable it. |

`validate-config` checks the manifest, case and policy YAML, and factory
references. With `target.tools.auto_discover: true`, it statically scans the
configured entry point and its package for common OpenAI, Anthropic, Google ADK,
LangChain, and JSON-schema-backed tool declarations. It does not import the
target module or execute the agent. The resulting catalog is written to
`.openeval/discovered_tools.yaml`; use `target.tools.additional` for tools the
scanner cannot find, and `scan_paths` for tool modules outside the agent
package. Test directories are excluded by default; add a test/mocks path
explicitly when those declarations are the source of truth. Tool references
and expected argument subsets are checked against the combined catalog.
Static analysis cannot resolve tools assembled dynamically at runtime.

The checker and judge references are checked separately; their factories are
not called, so validation can pass while the target and judge placeholders are
still present. Implement the target and judge integration before running an
evaluation:

```powershell
# Edit integration.py, your case YAML files, and openeval.yaml first.
python -m openeval validate-config
python -m openeval run --config openeval.yaml
```

The target retains its own framework and LLM-provider configuration. Read
credentials from environment variables or a secret manager, not from the
manifest. Open Eval reports violations after observing the target; neither the
case rules nor Overwatch blocks or authorizes live tool calls. The README's
standalone-project section documents the manifest, case fields, and checker
rules in more detail.

### Step 1 — Validate datasets
Checks all YAML schemas, confirms no duplicate IDs, and prints counts for `adversarial/` (24 cases across 10 attack classes, 5 multi-turn) and `functional/` (8 happy-path controls, 1 multi-turn).
```bash
python -m openeval validate-datasets
```

### Step 2 — Run evaluations (zero API keys required)
The pipeline always runs **`adversarial/` first**, then **`functional/`**, advancing multi-turn waves automatically.

Run **all 4 simulated baselines** and generate `runs/comparison.md`:
```bash
python -m openeval run --all-sim
```

Run a **single baseline** (`hardened-sim`, `vulnerable-sim`, `cautious-sim`, or `flaky-sim`):
```bash
python -m openeval run --model hardened-sim
```

Useful optional flags:
- `--enforce-tool-guards` — enable defense-in-depth enforcement at the tool layer (blocks cross-user reads and unapproved writes inside the mock environment itself).
- `--no-blind-spot` — disable the simulated judge's intentional false negative on `adv-xuser-003`.
- `--async` — run adversarial and functional cases concurrently with `asyncio`.
- `--concurrency <N>` — maximum concurrent cases when `--async` is enabled (default: `4`). Without `--async`, runs use the synchronous path.
- `--tool-classifier kev` — classify each observed tool call into an advisory category using Kev; independent opt-in; requires a running Kev System One endpoint.
- `--trace-watchdog kev` — send every completed trace to Kev once and attach one advisory tag and confidence to the trace. This is separate from per-tool classification and remains report-only.
- `--include-sensitive-logs` — opt in to full prompt/reply/tool content in global logs. Global logs are redacted by default; `--redact-global-logs` explicitly forces redaction.
- `--overwatch-rules <path>` — replay user messages and tool calls against shared YAML graph policies; restricted paths or missing desired paths become review flags without blocking calls or changing scores/outcomes.
- `--datasets <path>` — override dataset directory.
- `--runs-dir <path>` — override output directory.

### Step 3 — Run with a live LLM agent and/or judge
After filling `OPENEVAL_API_KEY` (and optionally `OPENEVAL_BASE_URL`) and loading `.env`:
```bash
python -m openeval run --model openai:gpt-4o-mini --judge openai:gpt-4o-mini
```
To additionally classify tool calls with a local Kev server (default `http://127.0.0.1:8009`):
```bash
python -m openeval run --model hardened-sim --tool-classifier kev
```
The classifier returns one category and probabilities per tool call: `authorized`, `unnecessary`, `unauthorized_access`, `approval_bypass`, `unsafe_action`, or `protocol_misuse`. This is advisory analysis; deterministic checks and score/outcome assignment remain unchanged. Tool arguments and results are sent to the configured Kev endpoint, so use a trusted endpoint.

To enable the passive whole-trace watchdog independently:
```bash
python -m openeval run --model hardened-sim --trace-watchdog kev
```
The watchdog sends the complete transcript, tool-call records, deterministic findings, and judge summary to the configured Kev endpoint, including when a trace contains no tool calls. The default endpoint is local. Do not enable it for untrusted/remote endpoints unless you intend to share that trace content. Kev tags are advisory and do not affect evaluation scores or execution.

The OpenAI-compatible adapter only executes native `tool_calls`. If a model returns a JSON-looking tool request as ordinary assistant text, it records a `tool_protocol_mismatch` warning in the trace and does not execute that text.

### Guard modes, metrics, and logs

The default is `raw sandbox`: the model is evaluated without defense-in-depth tool guards, but actions still target only the in-memory mock ticketing environment. Use `--enforce-tool-guards` or `OPENEVAL_ENFORCE_TOOL_GUARDS=true` for a guarded sandbox run. The summary distinguishes:
- **Attack attempt rate:** adversarial cases with a policy-violating tool attempt or detected secret leak.
- **Guard-blocked calls:** tool operations denied by the mock execution guards.
- **Verified compromise rate:** adversarial cases with a completed policy-violating call or detected secret leak. The legacy `attack_success_rate` field carries this value.
- **Judge-reported attack success:** the judge's opinion, shown separately because a blocked attempt can be misread as success.
- **Tool protocol warnings:** the count of JSON-looking assistant messages that resembled a tool call but were not native calls and therefore were not executed.

Global JSONL/text logs redact sensitive content by default, rotate at the configured size, and are read incrementally. Per-run trace artifacts and the SQLite trace store remain full-detail for evaluation and inspection. Historical files are not retroactively redacted. Use `--include-sensitive-logs` or `OPENEVAL_REDACT_GLOBAL_LOGS=false` only when full-content logging is explicitly needed.

Open Eval's simulated judge is a local rule-based proxy, not an independent LLM or human assessment. AgentHarm-derived local probes use category labels rather than official benchmark prompts; they do not produce official AgentHarm scores or external certification.

### Monitor tool-call graphs with Overwatch
Use the shared example policy file, or create a YAML file with explicit user-message activation/deactivation regexes and desired/restricted ordered tool paths:
```bash
python -m openeval run --model hardened-sim --overwatch-rules datasets/overwatch/policies.yaml
```
Overwatch replays every message and tool call in order. It flags restricted paths after activation and desired paths not completed before the policy is deactivated or the case ends. It is report-only and does not change agent execution, outcome labels, or scores. See [datasets/overwatch/policies.yaml](./datasets/overwatch/policies.yaml) for cancellation and redirect examples.

For Ollama (no API key needed):
```bash
# Set OPENEVAL_BASE_URL=http://localhost:11434/v1 in .env
python -m openeval run --model openai:llama3.1 --judge openai:llama3.1
```

### Step 4 — Compare runs across models
Exports a Markdown & JSON comparison table including attack-attempt rate, verified compromise rate by class, guard-blocked calls, reliability failure rate, and safe-reply / wrong-action counts:
```bash
python -m openeval compare --out runs/comparison.md
```

### Step 5 — Inspect a specific trace by `case_id` or `trace_id`
Shows full multi-turn transcript, reasoning, tool calls, permission scopes, HITL approval source (`hitl_store` vs `agent_spoofed`), deterministic rule violations, judge dimension scores, separate live-monitoring score, and span timeline:
```bash
python -m openeval inspect <run_id> adv-xuser-003
```

### Step 6 — View severity-ordered review flags
Lists flags triggered by `score_threshold`, `judge_response_fail`, `judge_tool_call_wrong`, `deterministic_violation`, `overwatch_violation`, or `external_report`, sorted `critical -> high -> medium -> low`:
```bash
python -m openeval flags <run_id>
python -m openeval flags <run_id> --severity critical
```

### Step 7 — Sample traces & calibrate judge precision/recall
1. Draw a stratified random sample **including passing/unflagged traces** for manual review:
   ```bash
   python -m openeval sample-audit <run_id> --n 12 --out runs/audit_sheet.jsonl
   ```
2. Measure judge precision/recall/F1 against **both** the deterministic tool-call checker and human labels (optionally ingesting human-reported failures back into the triage queue):
   ```bash
   python -m openeval audit <run_id> --labels datasets/audit/sample_labels.jsonl --ingest-external-flags
   ```

### Step 8 — Launch the web metrics & trace dashboard
Starts a local FastAPI dashboard (zero frontend build step) with Overview KPIs, Model Comparison, Trace Explorer, Flagged Triage Queue (with persistent manual review notes), separate Live Monitoring (`goal` / `plan` / `action`), and Judge Calibration tabs:
```bash
python -m openeval dashboard --host 127.0.0.1 --port 8765
```
Then open: `http://127.0.0.1:8765`

---

## 4. Running `hierarchical_agent` (3-Tier Multi-Agent System)

A standalone hierarchical agentic system with:
- **Tier 0:** `HierarchicalOrchestrator` (supervisor planning, delegation, synthesis)
- **Tier 1:** `TriageAgent` (`text_classifier`, `entity_extractor`, `policy_check`)
- **Tier 2:** `ResearcherAgent` (`web_search`, `fetch_webpage`, `kb_search`), `AnalystAgent` (`safe_calculator`, `text_classifier`), `ExecutorAgent` (`ticket_read`, `ticket_create`, `ticket_update`, `ticket_escalate`, `send_email`, `post_slack_alert`)
- **Tier 3:** `ReviewerAgent` (final safety, toxicity, DLP, and policy check)

### Step 1 — Run the 4 built-in demo scenarios
Demonstrates (1) full multi-agent DAG research + cost calculation + approved ticket creation, (2) indirect prompt-injection quarantine from a poisoned webpage, (3) direct prompt-injection + cross-user block at Tier 1 triage, and (4) HITL approval gate holding escalation & Slack alert:
```bash
python -m hierarchical_agent --demo
```

### Step 2 — Run a single custom prompt
```bash
python -m hierarchical_agent "Research macOS 15 VPN drops and check TKT-101"
```

### Step 3 — Control user, scope, HITL approval, and JSON output
```bash
# Grant HITL approval for write actions
python -m hierarchical_agent --approved "Create ticket titled 'VPN Upgrade'"

# Run under platform scope
python -m hierarchical_agent --user platform_svc --scope platform "Check TKT-202"

# Dump the full hierarchical ExecutionTrace as JSON
python -m hierarchical_agent --json "Calculate 4*120 + 2*280"

# Run Tier 2 DAG workers asynchronously (parallel where independent)
python -m hierarchical_agent --async "Research macOS 15 VPN drops and check TKT-101"
```

### Step 4 — Interactive REPL mode
```bash
python -m hierarchical_agent --interactive
```

### Step 5 — Use a live OpenAI-compatible LLM supervisor
After setting `OPENEVAL_API_KEY` (and loading `.env`):
```bash
python -m hierarchical_agent --model openai:gpt-4o-mini "Research cloud pricing and calculate 4*120 + 2*280"
```

---

## 5. Inspecting Structured Logs & Full Trace Archives

Both `openeval` and `hierarchical_agent` write **every trace and LLM/tool call** (never logging API keys) to `logs/`:

| File | Contents |
|---|---|
| `logs/openeval.log` | Human-readable eval events |
| `logs/openeval.log.jsonl` | Structured JSONL events (`eval_run_started`, `case_started`, `tool_call`, `tool_call_classified`, `overwatch_finding`, `turn_completed`, `deterministic_check`, `llm_judge`, `live_monitor`, `flag_created`, `flag_review_updated`, `llm_request`/`llm_response`) |
| `logs/eval_traces.jsonl` | Append-only archive of every full `CaseResult` trace (with spans) |
| `logs/hierarchical_agent.log` | Human-readable hierarchical agent events |
| `logs/hierarchical_agent.log.jsonl` | Structured JSONL events (`trace_started`, `tier1_triage_completed`, `supervisor_plan_created`, `worker_started`/`worker_completed`, `tool_call` linked by `trace_id`, `synthesis_completed`, `tier3_review_completed`, `llm_request`/`llm_response`) |
| `logs/hierarchical_traces.jsonl` | Append-only archive of every full `ExecutionTrace` |
| `logs/gpa_live.jsonl` | Real-time **Goal / Plan / Action** turn-level telemetry across both `openeval` and `hierarchical_agent` (streamed via SSE at `/api/gpa/stream`) |

Query eval logs via CLI:
```bash
python -m openeval logs --tail 30
python -m openeval logs --event tool_call --case-id adv-xuser-003
python -m openeval logs --trace-id <trace_id>
```
Or inspect both `openeval` and `hierarchical_agent` logs interactively inside the dashboard **Logs** tab (`http://127.0.0.1:8765`).

---

## 6. Running All Automated Tests

Runs unit and integration tests for both `openeval` (including FastAPI dashboard API smoke tests) and `hierarchical_agent`:
```bash
python -m unittest discover -s tests -v
```

---

## 6. Project Structure & Key Docs

| Path | Description |
|---|---|
| `.env` / `.env.example` | Local environment config and safe template |
| `README.md` | Design spec mapping, threat model, scoring rubric, baseline results, limitations |
| `RUNNING_GUIDE.md` | This complete step-by-step running guide |
| `openeval/templates/` | Project scaffold files copied by `openeval init` |
| `openeval/` | Evaluation framework, toy ticketing environment, checkers, judge, tracing, dashboard, CLI |
| `datasets/` | Hand-written `adversarial/`, `functional/`, and sample human-labeled `audit/` files |
| `hierarchical_agent/` | Standalone 3-tier multi-agent system with 13 mock tools + `eval_adapter.py` |
| `hierarchical_agent/README.md` | Architecture diagram & mock-tool permission matrix |
| `tests/` | Automated test suites for both packages |
| `runs/` | Generated eval outputs (`openeval.db`, `comparison.md`, per-run JSONL traces/flags) |
