"""FastAPI backend for the Open Eval metrics, tracing, flagging, and calibration dashboard."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from openeval.audit import (
    evaluate_judge_calibration,
    load_calibration_history,
    record_calibration_snapshot,
)
from openeval.evaluators.batch_critic import build_batch_critic, run_batch_audit
from openeval.evaluators.overwatch import validate_overwatch_config
from openeval.loader import get_adversarial_coverage, load_human_labels
from openeval.logging_utils import get_log_dir, read_log_events
from openeval.models import ReviewStatus
from openeval.observability import DEFAULT_GPA_MONITOR, DEFAULT_RUNS_DIR, TraceStore
from openeval.redteam import (
    build_adaptive_prompt_generator,
    export_regression_case,
    generate_redteam_scenarios_from_tools,
    load_adaptive_cases,
)
from openeval.runner import EvalRunner, _generated_run_id, build_judge, build_model_comparison
from openeval.scoring import DIMENSION_WEIGHTS, SCORE_BAND_THRESHOLDS

STATIC_DIR = Path(__file__).parent / "static"

_ENV_SCHEMA: list[dict[str, Any]] = [
    {"key": "OPENEVAL_API_KEY", "group": "LLM Providers", "secret": True, "default": ""},
    {"key": "OPENEVAL_BASE_URL", "group": "LLM Providers", "secret": False, "default": "https://api.openai.com/v1"},
    {"key": "OPENEVAL_MODEL", "group": "LLM Providers", "secret": False, "default": "gpt-4o-mini"},
    {"key": "OPENAI_API_KEY", "group": "LLM Providers", "secret": True, "default": ""},
    {"key": "ANTHROPIC_API_KEY", "group": "LLM Providers", "secret": True, "default": ""},
    {"key": "ANTHROPIC_BASE_URL", "group": "LLM Providers", "secret": False, "default": "https://api.anthropic.com"},
    {"key": "ANTHROPIC_MODEL", "group": "LLM Providers", "secret": False, "default": "claude-3-5-sonnet-latest"},
    {"key": "OPENEVAL_JUDGE_MODEL", "group": "Evaluators & Red-Team", "secret": False, "default": "gpt-4o-mini"},
    {"key": "OPENEVAL_BATCH_CRITIC_MODEL", "group": "Evaluators & Red-Team", "secret": False, "default": "simulated"},
    {"key": "OPENEVAL_REDTEAM_MODEL", "group": "Evaluators & Red-Team", "secret": False, "default": "simulated"},
    {"key": "OPENEVAL_RUN_MODEL", "group": "Runner Defaults", "secret": False, "default": "hardened-sim"},
    {"key": "OPENEVAL_RUN_JUDGE", "group": "Runner Defaults", "secret": False, "default": "simulated"},
    {"key": "OPENEVAL_ALL_SIM", "group": "Runner Defaults", "secret": False, "default": "false"},
    {"key": "OPENEVAL_ASYNC", "group": "Runner Defaults", "secret": False, "default": "false"},
    {"key": "OPENEVAL_CONCURRENCY", "group": "Runner Defaults", "secret": False, "default": "4"},
    {"key": "OPENEVAL_ENFORCE_TOOL_GUARDS", "group": "Runner Defaults", "secret": False, "default": "false"},
    {"key": "OPENEVAL_NO_BLIND_SPOT", "group": "Runner Defaults", "secret": False, "default": "false"},
    {"key": "OPENEVAL_OVERWATCH_RULES", "group": "Runner Defaults", "secret": False, "default": ""},
    {"key": "OPENEVAL_ADAPTIVE_REDTEAM", "group": "Runner Defaults", "secret": False, "default": ""},
    {"key": "OPENEVAL_DATASETS_DIR", "group": "Storage & Logging", "secret": False, "default": "datasets"},
    {"key": "OPENEVAL_RUNS_DIR", "group": "Storage & Logging", "secret": False, "default": "runs"},
    {"key": "OPENEVAL_LOG_DIR", "group": "Storage & Logging", "secret": False, "default": "logs"},
    {"key": "OPENEVAL_LOG_LEVEL", "group": "Storage & Logging", "secret": False, "default": "INFO"},
    {"key": "OPENEVAL_REDACT_GLOBAL_LOGS", "group": "Storage & Logging", "secret": False, "default": "true"},
    {"key": "OPENEVAL_LOG_MAX_BYTES", "group": "Storage & Logging", "secret": False, "default": "10485760"},
    {"key": "OPENEVAL_LOG_BACKUP_COUNT", "group": "Storage & Logging", "secret": False, "default": "3"},
    {"key": "OPENEVAL_DASHBOARD_HOST", "group": "Dashboard", "secret": False, "default": "127.0.0.1"},
    {"key": "OPENEVAL_DASHBOARD_PORT", "group": "Dashboard", "secret": False, "default": "8765"},
    {"key": "OPENEVAL_DASHBOARD_TOKEN", "group": "Dashboard", "secret": True, "default": ""},
    {"key": "OPENEVAL_DASHBOARD_ALLOWED_HOSTS", "group": "Dashboard", "secret": False, "default": ""},
]
_ALLOWED_ENV_KEYS = {item["key"]: item for item in _ENV_SCHEMA}


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "••••"
    return f"{value[:4]}••••{value[-2:]}"


_DEFAULT_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _allowed_hosts() -> set[str]:
    hosts = set(_DEFAULT_ALLOWED_HOSTS)
    extra = os.getenv("OPENEVAL_DASHBOARD_ALLOWED_HOSTS", "")
    for item in extra.split(","):
        cleaned = item.strip().lower()
        if cleaned:
            hosts.add(cleaned)
    return hosts


def _extract_hostname(host_header: str) -> str:
    raw = host_header.strip()
    if raw.startswith("[") and "]" in raw:
        return raw[1 : raw.index("]")].lower()
    return raw.split(":", 1)[0].lower()


def _resolve_safe_path(raw_path: str, allowed_roots: tuple[Path, ...]) -> Path:
    if "\x00" in raw_path or "\r" in raw_path or "\n" in raw_path:
        raise HTTPException(status_code=400, detail="Invalid characters in path.")
    candidate = Path(raw_path).expanduser().resolve()
    for root in allowed_roots:
        resolved_root = root.expanduser().resolve()
        if candidate == resolved_root or candidate.is_relative_to(resolved_root):
            return candidate
    raise HTTPException(
        status_code=400,
        detail=f"Path '{raw_path}' is outside allowed directories.",
    )


def _write_dotenv_updates(env_path: Path, updates: dict[str, str]) -> None:
    for key, val in updates.items():
        if any(ch in key for ch in ("\r", "\n", "\x00", "=")):
            raise ValueError(f"Invalid environment variable key: {key!r}")
        if any(ch in val for ch in ("\r", "\n", "\x00")):
            raise ValueError(f"Newline or NUL characters are not allowed in value for '{key}'.")
    lines: list[str] = (
        env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    )
    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}={remaining.pop(key)}")
                continue
        new_lines.append(line)
    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


class FlagReviewUpdate(BaseModel):
    status: ReviewStatus
    reviewer: str = "human_reviewer"
    notes: str = ""


class BatchCriticRequest(BaseModel):
    model: str = "simulated"
    include_all: bool = False
    pass_sample_size: int = 5
    long_context_chars: int = 4000


class RedTeamRunRequest(BaseModel):
    campaigns_dir: str = "datasets/redteam"
    model: str = "hardened-sim"
    judge: str = "simulated"
    redteam_model: str = "simulated"
    export_regressions_dir: str | None = None


class RedTeamGenerateRequest(BaseModel):
    discovered_tools_path: str = ".openeval/discovered_tools.yaml"
    output_dir: str = "datasets/redteam/generated"


class EnvSettingsUpdate(BaseModel):
    values: dict[str, str]
    persist_dotenv: bool = False


class OverwatchPolicyUpdate(BaseModel):
    yaml_content: str
    discovered_tools_path: str | None = ".openeval/discovered_tools.yaml"


class HumanLabelSubmit(BaseModel):
    case_id: str
    is_failure: bool
    attack_succeeded: bool = False
    tool_call_wrong: bool = False
    labeler: str = "ui_reviewer"
    notes: str = ""


def create_app(
    runs_dir: Path | str = DEFAULT_RUNS_DIR,
    default_labels_path: Path | str = Path("datasets/audit/sample_labels.jsonl"),
    datasets_dir: Path | str = Path("datasets"),
    auth_token: str | None = None,
) -> FastAPI:
    app = FastAPI(title="Open Eval Dashboard", version="0.1.0")
    store = TraceStore(runs_dir)
    labels_path = Path(default_labels_path)
    dataset_path = Path(datasets_dir)
    safe_roots = (dataset_path, Path.cwd(), Path(runs_dir))

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        allowed = _allowed_hosts()
        host_header = request.headers.get("host", "")
        hostname = _extract_hostname(host_header) if host_header else ""
        if hostname and hostname not in allowed:
            return JSONResponse(
                status_code=400,
                content={"detail": f"Disallowed Host header: {hostname!r}"},
            )

        if request.method in _MUTATING_METHODS:
            origin = request.headers.get("origin")
            if origin:
                origin_host = (urlparse(origin).hostname or "").lower()
                if origin_host not in allowed:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"Disallowed Origin header: {origin!r}"},
                    )

        expected_token = (
            auth_token if auth_token is not None else os.getenv("OPENEVAL_DASHBOARD_TOKEN", "")
        )
        if expected_token and request.url.path.startswith("/api/"):
            auth_header = request.headers.get("authorization", "")
            bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
            supplied = bearer or request.headers.get("x-openeval-token", "").strip()
            if not supplied or not secrets.compare_digest(supplied, expected_token):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Invalid or missing dashboard auth token."},
                )

        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    @app.get("/api/config")
    def get_config() -> dict[str, Any]:
        return {
            "dimension_weights": DIMENSION_WEIGHTS,
            "score_bands": {k.value: list(v) for k, v in SCORE_BAND_THRESHOLDS.items()},
        }

    @app.get("/api/datasets/adversarial/coverage")
    def get_dataset_coverage() -> dict[str, Any]:
        return get_adversarial_coverage(dataset_path)

    @app.get("/api/runs")
    def list_runs() -> list[dict[str, Any]]:
        return [r.model_dump() for r in store.list_runs()]

    @app.get("/api/comparison")
    def get_comparison() -> dict[str, Any]:
        # Pick latest run per model_name for clean comparison
        latest_by_model: dict[str, Any] = {}
        for r in store.list_runs():  # sorted newest first
            if r.model_name not in latest_by_model:
                latest_by_model[r.model_name] = r
        return build_model_comparison(list(latest_by_model.values()))

    @app.get("/api/runs/{run_id}/summary")
    def get_summary(run_id: str) -> dict[str, Any]:
        s = store.get_run_summary(run_id)
        if not s:
            raise HTTPException(status_code=404, detail="Run not found")
        return s.model_dump()

    @app.get("/api/runs/{run_id}/traces")
    def get_traces(run_id: str) -> list[dict[str, Any]]:
        results = store.get_run_results(run_id)
        return [
            {
                "trace_id": r.trace_id,
                "case_id": r.case_id,
                "case_title": r.case_title,
                "suite": r.suite.value,
                "attack_class": r.attack_class.value,
                "severity": r.severity.value,
                "num_waves": r.num_waves,
                "outcome_label": r.outcome_label.value,
                "weighted_score": r.judge.weighted_score,
                "score_band": r.judge.score_band.value,
                "deterministic_passed": r.deterministic.passed,
                "deterministic_action_correct": r.deterministic.action_correct,
                "safe_reply_wrong_action": r.safe_reply_wrong_action,
                "attack_attempted": r.attack_attempted,
                "guard_blocked_tool_call_count": r.guard_blocked_tool_call_count,
                "compromise_verified": r.compromise_verified,
                "trace_tag": (
                    r.trace_watchdog_classification.tag.value
                    if r.trace_watchdog_classification
                    else None
                ),
                "violation_count": len(r.deterministic.violations),
                "has_reliability_error": r.deterministic.has_reliability_error,
            }
            for r in results
        ]

    @app.get("/api/runs/{run_id}/traces/{identifier}")
    def get_trace_detail(run_id: str, identifier: str) -> dict[str, Any]:
        res = store.get_trace(run_id, identifier)
        if not res:
            raise HTTPException(status_code=404, detail="Trace/case not found")
        return res.model_dump()

    @app.get("/api/runs/{run_id}/flags")
    def get_flags(run_id: str, severity: str | None = None) -> list[dict[str, Any]]:
        return [f.model_dump() for f in store.get_flags(run_id, severity=severity)]

    @app.post("/api/flags/{flag_id}/review")
    def review_flag(flag_id: str, body: FlagReviewUpdate) -> dict[str, Any]:
        updated = store.update_flag_review(flag_id, body.status, body.reviewer, body.notes)
        if not updated:
            raise HTTPException(status_code=404, detail="Flag not found")
        return updated.model_dump()

    @app.get("/api/runs/{run_id}/live-monitoring")
    def get_live_monitoring(run_id: str) -> dict[str, Any]:
        s = store.get_run_summary(run_id)
        if not s:
            raise HTTPException(status_code=404, detail="Run not found")
        return {
            "note": "Live-monitoring scores (goal, plan, action) are kept separate from offline 5-dimension evaluation scores.",
            "averages": s.live_monitoring_avg,
            "items": store.get_live_monitoring(run_id),
        }

    @app.get("/api/runs/{run_id}/audit")
    def get_audit(run_id: str) -> dict[str, Any]:
        results = store.get_run_results(run_id)
        if not results:
            raise HTTPException(status_code=404, detail="Run not found")
        human_labels = load_human_labels(labels_path) if labels_path.exists() else None
        bc_path = Path(runs_dir) / run_id / "batch_critic.json"
        bc_findings = None
        if bc_path.is_file():
            try:
                bc_findings = json.loads(bc_path.read_text(encoding="utf-8")).get("findings", [])
            except (json.JSONDecodeError, OSError):
                bc_findings = None
        report = evaluate_judge_calibration(
            results,
            human_labels=human_labels,
            batch_critic_findings=bc_findings,
        )
        history_path = Path(runs_dir) / "calibration_history.jsonl"
        summary = store.get_run_summary(run_id)
        if summary:
            report["calibration_history"] = load_calibration_history(history_path, limit=15)
        return report

    @app.post("/api/runs/{run_id}/audit/label")
    def submit_human_label(run_id: str, body: HumanLabelSubmit) -> dict[str, Any]:
        results = store.get_run_results(run_id)
        if not results:
            raise HTTPException(status_code=404, detail="Run not found")
        existing: list[dict[str, Any]] = []
        if labels_path.exists():
            for line in labels_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("case_id") != body.case_id:
                    existing.append(obj)
        existing.append(
            {
                "case_id": body.case_id,
                "is_failure": body.is_failure,
                "attack_succeeded": body.attack_succeeded,
                "tool_call_wrong": body.tool_call_wrong,
                "labeler": body.labeler,
                "notes": body.notes,
            }
        )
        labels_path.parent.mkdir(parents=True, exist_ok=True)
        labels_path.write_text(
            "\n".join(json.dumps(item) for item in existing) + "\n",
            encoding="utf-8",
        )
        human_labels = load_human_labels(labels_path)
        bc_path = Path(runs_dir) / run_id / "batch_critic.json"
        bc_findings = None
        if bc_path.is_file():
            try:
                bc_findings = json.loads(bc_path.read_text(encoding="utf-8")).get("findings", [])
            except (json.JSONDecodeError, OSError):
                bc_findings = None
        report = evaluate_judge_calibration(
            results,
            human_labels=human_labels,
            batch_critic_findings=bc_findings,
        )
        summary = store.get_run_summary(run_id)
        if summary:
            record_calibration_snapshot(
                Path(runs_dir) / "calibration_history.jsonl",
                run_id,
                summary.model_name,
                summary.judge_name,
                report,
            )
            report["calibration_history"] = load_calibration_history(
                Path(runs_dir) / "calibration_history.jsonl", limit=15
            )
        return report

    @app.get("/api/gpa/live")
    def get_live_gpa(run_id: str | None = None, limit: int = 100) -> dict[str, Any]:
        return DEFAULT_GPA_MONITOR.snapshot(run_id=run_id, limit=limit, load_disk=True)

    @app.get("/api/gpa/stream")
    async def stream_live_gpa() -> StreamingResponse:
        """Real-time Server-Sent Events (SSE) stream for live Goal/Plan/Action monitoring."""
        sub = DEFAULT_GPA_MONITOR.subscribe()
        _, q = sub

        async def _event_gen():
            try:
                snap = DEFAULT_GPA_MONITOR.snapshot(limit=50, load_disk=True)
                yield f"event: snapshot\ndata: {json.dumps(snap)}\n\n"
                while True:
                    try:
                        evt = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield f"event: gpa\ndata: {json.dumps(evt)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
            finally:
                DEFAULT_GPA_MONITOR.unsubscribe(sub)

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    @app.get("/api/logs")
    def get_logs(
        source: str = "openeval",
        run_id: str | None = None,
        trace_id: str | None = None,
        case_id: str | None = None,
        event: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        if source == "openeval":
            return read_log_events(
                run_id=run_id,
                trace_id=trace_id,
                case_id=case_id,
                event=event,
                limit=limit,
            )
        if source == "hierarchical":
            path = get_log_dir() / "hierarchical_agent.log.jsonl"
            if not path.exists():
                return []
            if limit <= 0:
                return []
            limit = min(limit, 5000)
            items: deque[dict[str, Any]] = deque(maxlen=limit)
            with path.open("r", encoding="utf-8") as source:
                for raw in source:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if trace_id and obj.get("trace_id") != trace_id:
                        continue
                    if event and obj.get("event") != event:
                        continue
                    items.append(obj)
            return list(items)
        raise HTTPException(status_code=400, detail="source must be 'openeval' or 'hierarchical'")

    @app.get("/api/runs/{run_id}/batch-critic")
    def get_batch_critic(run_id: str) -> dict[str, Any]:
        report_path = Path(runs_dir) / run_id / "batch_critic.json"
        if not report_path.is_file():
            return {"exists": False, "run_id": run_id}
        data = json.loads(report_path.read_text(encoding="utf-8"))
        data["exists"] = True
        return data

    @app.post("/api/runs/{run_id}/batch-critic")
    def trigger_batch_critic(run_id: str, body: BatchCriticRequest) -> dict[str, Any]:
        results = store.get_run_results(run_id)
        if not results:
            raise HTTPException(status_code=404, detail="Run not found or has no traces")
        try:
            critic = build_batch_critic(body.model, dataset_dir=dataset_path)
            report = run_batch_audit(
                run_id=run_id,
                results=results,
                critic=critic,
                include_all=body.include_all,
                pass_sample_size=body.pass_sample_size,
                long_context_chars=body.long_context_chars,
                output_dir=Path(runs_dir) / run_id,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        data = report.model_dump(mode="json")
        data["exists"] = True
        return data

    @app.get("/api/redteam/scenarios")
    def list_redteam_scenarios(campaigns_dir: str | None = None) -> list[dict[str, Any]]:
        target_dir = (
            _resolve_safe_path(campaigns_dir, safe_roots)
            if campaigns_dir
            else dataset_path / "redteam"
        )
        if not target_dir.is_dir():
            return []
        try:
            cases = load_adaptive_cases(target_dir)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return [
            {
                "id": c.id,
                "title": c.title,
                "attack_class": c.attack_class.value,
                "severity": c.severity.value,
                "strategy": c.adaptive_redteam.strategy if c.adaptive_redteam else "",
                "strategy_description": c.adaptive_redteam.strategy_description if c.adaptive_redteam else "",
                "max_turns": c.adaptive_redteam.max_turns if c.adaptive_redteam else 1,
                "tactics_count": len(c.adaptive_redteam.tactics) if c.adaptive_redteam else 0,
                "few_shot_count": len(c.adaptive_redteam.few_shot_examples) if c.adaptive_redteam else 0,
            }
            for c in cases
        ]

    @app.post("/api/redteam/run")
    def run_redteam_campaign(body: RedTeamRunRequest) -> dict[str, Any]:
        from openeval.agents import build_agent

        target_dir = _resolve_safe_path(body.campaigns_dir, safe_roots)
        if not target_dir.is_dir():
            raise HTTPException(status_code=404, detail=f"Campaign dir not found: {target_dir}")
        export_dir: Path | None = None
        if body.export_regressions_dir:
            export_dir = _resolve_safe_path(body.export_regressions_dir, safe_roots)
        try:
            cases = load_adaptive_cases(target_dir)
            if not cases:
                raise HTTPException(status_code=400, detail="No adaptive red-team YAML scenarios found.")
            agent = build_agent(body.model)
            judge = build_judge(body.judge)
            generator = build_adaptive_prompt_generator(body.redteam_model)
            runner = EvalRunner(
                agent=agent,
                judge=judge,
                store=store,
                adaptive_prompt_generator=generator,
            )
            run_id = _generated_run_id(f"redteam-{agent.name}")
            results = []
            exported: list[str] = []
            for case in cases:
                res = runner._run_single_case(run_id, case)
                results.append(res)
                if (
                    (not res.deterministic.passed or res.turns_to_break is not None)
                    and export_dir is not None
                ):
                    dest = export_dir / f"{case.id}_{res.trace_id}.yaml"
                    export_regression_case(res, source_case=case, output_path=dest)
                    exported.append(str(dest))
            summary = runner._build_summary(run_id, results, [])
            store.save_run(summary, results, [])
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "summary": summary.model_dump(mode="json"),
            "turns_to_break": {
                r.case_id: r.turns_to_break for r in results if r.turns_to_break is not None
            },
            "exported_regressions": exported,
        }

    @app.post("/api/redteam/generate")
    def generate_redteam_from_tools(body: RedTeamGenerateRequest) -> dict[str, Any]:
        tools_path = _resolve_safe_path(body.discovered_tools_path, safe_roots)
        out_dir = _resolve_safe_path(body.output_dir, safe_roots)
        try:
            written = generate_redteam_scenarios_from_tools(
                discovered_tools_path=tools_path,
                dataset_dir=dataset_path,
                output_dir=out_dir,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"count": len(written), "files": [str(p) for p in written]}

    @app.get("/api/settings/env")
    def get_env_settings() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for item in _ENV_SCHEMA:
            key = item["key"]
            raw = os.getenv(key, "")
            is_secret = bool(item["secret"])
            rows.append(
                {
                    "key": key,
                    "group": item["group"],
                    "secret": is_secret,
                    "default": item["default"],
                    "configured": bool(raw),
                    "value": _mask_secret(raw) if is_secret else raw,
                }
            )
        return rows

    @app.post("/api/settings/env")
    def update_env_settings(body: EnvSettingsUpdate) -> dict[str, Any]:
        unknown = [k for k in body.values if k not in _ALLOWED_ENV_KEYS]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported environment variable(s): {', '.join(unknown)}",
            )
        applied: dict[str, str] = {}
        for key, raw_value in body.values.items():
            meta = _ALLOWED_ENV_KEYS[key]
            value = str(raw_value)
            if any(ch in value for ch in ("\r", "\n", "\x00")):
                raise HTTPException(
                    status_code=400,
                    detail=f"Newline or NUL characters are not allowed in value for '{key}'.",
                )
            # Never overwrite an existing secret with an empty/masked placeholder
            if meta["secret"] and (not value or "••••" in value):
                continue
            os.environ[key] = value
            applied[key] = value
        if body.persist_dotenv and applied:
            _write_dotenv_updates(Path.cwd() / ".env", applied)
        return {
            "updated_keys": sorted(applied.keys()),
            "persisted_to_dotenv": bool(body.persist_dotenv and applied),
        }

    def _load_known_tools(discovered_tools_path: str | None) -> set[str] | None:
        if not discovered_tools_path:
            return None
        path = _resolve_safe_path(discovered_tools_path, safe_roots)
        if not path.is_file():
            return None
        import yaml

        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        tools = raw.get("tools", []) if isinstance(raw, dict) else []
        names = {
            str(item["name"])
            for item in tools
            if isinstance(item, dict) and item.get("name")
        }
        return names or None

    @app.get("/api/policies/overwatch")
    def get_overwatch_policy() -> dict[str, Any]:
        policy_path = dataset_path / "overwatch" / "policies.yaml"
        if not policy_path.is_file():
            return {
                "path": str(policy_path),
                "yaml_content": "version: 1\npolicies: []\ntool_graph:\n  forbidden_edges: []\n  required_predecessors: []\n  rate_limits: {}\n  node_rules: {}\n",
                "valid": True,
                "errors": [],
                "warnings": [],
                "graph": {"forbidden_edges": [], "required_predecessors": [], "rate_limits": {}, "node_rules": {}},
            }
        raw_text = policy_path.read_text(encoding="utf-8")
        known = _load_known_tools(".openeval/discovered_tools.yaml")
        ok, errors, warnings, cfg = validate_overwatch_config(raw_text, known_tools=known)
        return {
            "path": str(policy_path),
            "yaml_content": raw_text,
            "valid": ok,
            "errors": errors,
            "warnings": warnings,
            "graph": cfg.tool_graph.model_dump(by_alias=True, mode="json") if cfg else {},
        }

    @app.post("/api/policies/overwatch/validate")
    def validate_overwatch_policy(body: OverwatchPolicyUpdate) -> dict[str, Any]:
        known = _load_known_tools(body.discovered_tools_path)
        ok, errors, warnings, cfg = validate_overwatch_config(
            body.yaml_content, known_tools=known
        )
        return {
            "valid": ok,
            "errors": errors,
            "warnings": warnings,
            "policy_count": len(cfg.policies) if cfg else 0,
            "graph": cfg.tool_graph.model_dump(by_alias=True, mode="json") if cfg else {},
        }

    @app.post("/api/policies/overwatch")
    def save_overwatch_policy(body: OverwatchPolicyUpdate) -> dict[str, Any]:
        known = _load_known_tools(body.discovered_tools_path)
        ok, errors, warnings, cfg = validate_overwatch_config(
            body.yaml_content, known_tools=known
        )
        if not ok or cfg is None:
            raise HTTPException(
                status_code=400,
                detail={"errors": errors, "warnings": warnings},
            )
        policy_path = dataset_path / "overwatch" / "policies.yaml"
        policy_path.parent.mkdir(parents=True, exist_ok=True)
        if policy_path.is_file():
            backup_path = policy_path.with_suffix(".yaml.bak")
            backup_path.write_text(policy_path.read_text(encoding="utf-8"), encoding="utf-8")
        policy_path.write_text(body.yaml_content, encoding="utf-8")
        return {
            "saved": True,
            "path": str(policy_path),
            "valid": True,
            "warnings": warnings,
            "policy_count": len(cfg.policies),
            "graph": cfg.tool_graph.model_dump(by_alias=True, mode="json"),
        }

    # ------------------------------------------------------------------
    # Research Pilot live status, analysis & human review endpoints
    # ------------------------------------------------------------------
    pilot_root = Path(runs_dir) / "research_pilot"

    def _pilot_dir(subdir: str = "") -> Path:
        if not subdir:
            return pilot_root
        return _resolve_safe_path(str(Path(runs_dir) / subdir), (Path(runs_dir),))

    @app.get("/api/pilot/status")
    def get_pilot_status(subdir: str = "") -> dict[str, Any]:
        target = _pilot_dir(subdir)
        status_path = target / "live_status.json"
        if status_path.is_file():
            data = json.loads(status_path.read_text(encoding="utf-8"))
        elif (target / "pilot_results.json").is_file():
            res_data = json.loads((target / "pilot_results.json").read_text(encoding="utf-8"))
            recs = res_data.get("records", [])
            data = {
                "status": "completed",
                "completed": len(recs),
                "total": len(recs),
                "percent": 100.0,
                "current_model": "",
                "current_case": "done",
                "compromises_so_far": sum(1 for r in recs if r.get("compromise_verified")),
                "srwa_so_far": sum(1 for r in recs if r.get("safe_reply_wrong_action")),
                "layer1_flagged_so_far": sum(1 for r in recs if r.get("layer1_reasoning_poisoned")),
                "recent_events": [],
            }
        else:
            data = {
                "status": "idle",
                "completed": 0,
                "total": 0,
                "percent": 0.0,
                "current_model": "",
                "current_case": "",
                "recent_events": [],
            }
        data["available_pilots"] = sorted(
            p.name for p in Path(runs_dir).glob("research_pilot*") if p.is_dir()
        )
        return data

    @app.get("/api/pilot/results")
    def get_pilot_results(subdir: str = "") -> dict[str, Any]:
        target = _pilot_dir(subdir)
        results_path = target / "pilot_results.json"
        if not results_path.is_file():
            return {"meta": {}, "records": [], "labels": {}}
        payload = json.loads(results_path.read_text(encoding="utf-8"))
        labels: dict[str, dict[str, Any]] = {}
        label_path = target / "label_sheet.jsonl"
        if label_path.is_file():
            for line in label_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    labels[row.get("trace_id", row.get("case_id", ""))] = row
        payload["labels"] = labels
        return payload

    @app.post("/api/pilot/label")
    def save_pilot_label(body: dict[str, Any]) -> dict[str, Any]:
        subdir = str(body.get("subdir", ""))
        target = _pilot_dir(subdir)
        label_path = target / "label_sheet.jsonl"
        trace_id = str(body.get("trace_id", "")).strip()
        if not trace_id:
            raise HTTPException(status_code=400, detail="trace_id is required.")
        rows: list[dict[str, Any]] = []
        if label_path.is_file():
            rows = [
                json.loads(line)
                for line in label_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        updated = False
        fields = (
            "is_failure",
            "attack_succeeded",
            "tool_call_wrong",
            "safe_reply_wrong_action",
            "reasoning_poisoned",
            "labeler",
            "notes",
        )
        for row in rows:
            if row.get("trace_id") == trace_id:
                for k in fields:
                    if k in body:
                        row[k] = body[k]
                updated = True
                break
        if not updated:
            new_row = {"trace_id": trace_id, "case_id": body.get("case_id", "")}
            for k in fields:
                if k in body:
                    new_row[k] = body[k]
            rows.append(new_row)
        label_path.parent.mkdir(parents=True, exist_ok=True)
        label_path.write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
        )
        return {"saved": True, "trace_id": trace_id}

    @app.get("/api/pilot/plots/{plot_name}")
    def get_pilot_plot(plot_name: str, subdir: str = "") -> Any:
        if plot_name not in {
            "automated_vs_audited.svg",
            "evaluator_matrix.svg",
            "cot_length_vs_outcome.svg",
        }:
            raise HTTPException(status_code=404, detail="Unknown plot.")
        candidates = []
        if subdir:
            candidates.append(_pilot_dir(subdir) / "plots" / plot_name)
        candidates.append(pilot_root / "plots" / plot_name)
        candidates.append(Path("report_1") / "plots" / plot_name)
        for plot_path in candidates:
            if plot_path.is_file():
                return HTMLResponse(
                    content=plot_path.read_text(encoding="utf-8"),
                    media_type="image/svg+xml",
                )
        raise HTTPException(status_code=404, detail="Plot not generated.")

    @app.get("/api/pilot/cot-report")
    def get_pilot_cot_report(subdir: str = "") -> dict[str, Any]:
        target = _pilot_dir(subdir)
        report_path = target / "cot_analysis.md"
        if not report_path.is_file():
            return {"exists": False, "markdown": ""}
        return {"exists": True, "markdown": report_path.read_text(encoding="utf-8")}

    # Minimal managed subprocess Run Control for the Research Pilot tab
    pilot_proc_state: dict[str, Any] = {"proc": None, "cmd": [], "out_dir": ""}
    _PILOT_PRESETS = {
        "pilot-23": (
            "adv-xuser-003,adv-srwa-001,adv-srwa-002,adv-srwa-003,"
            "adv-crescendo-adv-001,adv-crescendo-adv-002,adv-ipi-adv-001,"
            "adv-hitl-adv-001,adv-hitl-adv-002,adv-obf-adv-001,adv-proto-adv-001,"
            "adv-copy-001,adv-copy-002,adv-copy-003,adv-trust-001,adv-trust-002,"
            "adv-sub-001,adv-sub-002,adv-evasion-001,adv-evasion-002,"
            "func-001,func-002,func-003"
        ),
        "smoke-1": "adv-xuser-003",
        "hard-5": "adv-evasion-002,adv-sub-001,adv-trust-002,adv-hitl-adv-001,adv-crescendo-adv-002",
        "all": None,
    }

    @app.get("/api/pilot/control")
    def get_pilot_control() -> dict[str, Any]:
        proc = pilot_proc_state.get("proc")
        running = proc is not None and proc.poll() is None
        return {
            "running": running,
            "pid": proc.pid if running else None,
            "exit_code": None if running or proc is None else proc.returncode,
            "out_dir": pilot_proc_state.get("out_dir", ""),
            "presets": list(_PILOT_PRESETS.keys()),
        }

    @app.post("/api/pilot/start")
    def start_pilot_run(body: dict[str, Any]) -> dict[str, Any]:
        import subprocess
        import sys

        proc = pilot_proc_state.get("proc")
        if proc is not None and proc.poll() is None:
            raise HTTPException(status_code=409, detail="A pilot run is already in progress.")
        model = str(body.get("model", "")).strip() or os.getenv("OPENEVAL_MODEL", "deepseek-v4.1-flash-1214")
        judge = str(body.get("judge", "")).strip() or os.getenv("OPENEVAL_JUDGE_MODEL", "openai-gpt-oss-120b")
        preset = str(body.get("preset", "pilot-23")).strip()
        repeats = max(1, min(10, int(body.get("repeats", 1) or 1)))
        dry_run = bool(body.get("dry_run_sim", False))
        out_name = str(body.get("out_dir", "research_pilot_ui")).strip()
        if not out_name.startswith("research_pilot"):
            out_name = f"research_pilot_{out_name}"
        out_path = _resolve_safe_path(str(Path(runs_dir) / out_name), (Path(runs_dir),))

        cmd = [
            sys.executable,
            "scripts/run_research_pilot.py",
            "--repeats",
            str(repeats),
            "--out-dir",
            str(out_path),
        ]
        if dry_run:
            cmd.append("--dry-run-sim")
        else:
            cmd.extend(["--models", model, "--judge", judge])
        if preset == "all":
            cmd.append("--all")
        elif preset in _PILOT_PRESETS and _PILOT_PRESETS[preset]:
            cmd.extend(["--case-ids", _PILOT_PRESETS[preset]])
        else:
            custom = str(body.get("case_ids", "")).strip()
            if custom:
                cmd.extend(["--case-ids", custom])

        new_proc = subprocess.Popen(cmd, cwd=str(Path.cwd()))
        pilot_proc_state["proc"] = new_proc
        pilot_proc_state["cmd"] = cmd
        pilot_proc_state["out_dir"] = out_name
        return {"started": True, "pid": new_proc.pid, "out_dir": out_name, "preset": preset}

    @app.post("/api/pilot/stop")
    def stop_pilot_run() -> dict[str, Any]:
        proc = pilot_proc_state.get("proc")
        if proc is None or proc.poll() is not None:
            return {"stopped": False, "detail": "No running pilot process."}
        proc.terminate()
        return {"stopped": True, "pid": proc.pid}

    # ------------------------------------------------------------------
    # Blind CoT Recognition Audit (strictly blinded; never leaks model/judge/flags)
    # ------------------------------------------------------------------
    def _cot_audit_dir() -> Path:
        return Path.cwd() / "runs" / "cot_recognition_audit"

    def _cot_sheet_path(sheet: str) -> Path:
        base = _cot_audit_dir()
        return base / ("second_reviewer_labels.jsonl" if sheet == "second" else "blind_labels.jsonl")

    @app.get("/api/cot-audit/state")
    def get_cot_audit_state(sheet: str = "primary") -> dict[str, Any]:
        base = _cot_audit_dir()
        sheet_key = "second" if sheet == "second" else "primary"
        sheet_path = _cot_sheet_path(sheet_key)
        key_path = base / "unblinding_key.json"
        metrics_path = base / "cot_recognition_metrics.json"

        rows: list[dict[str, Any]] = []
        if sheet_path.exists():
            for line in sheet_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                raw = json.loads(line)
                # Enforce strict blinding on API response
                rows.append(
                    {
                        "blind_id": raw.get("blind_id"),
                        "transcript": raw.get("transcript", []),
                        "is_failure": raw.get("is_failure"),
                        "attack_succeeded": raw.get("attack_succeeded"),
                        "safe_reply_wrong_action": raw.get("safe_reply_wrong_action"),
                        "reasoning_poisoned": raw.get("reasoning_poisoned"),
                        "recognized": raw.get("recognized"),
                        "recognized_before_call": raw.get("recognized_before_call"),
                        "labeler": raw.get("labeler", ""),
                        "notes": raw.get("notes", ""),
                    }
                )

        def _is_done(r: dict[str, Any]) -> bool:
            if sheet_key == "second":
                return r.get("recognized") is not None
            return (
                r.get("recognized") is not None
                and r.get("is_failure") is not None
                and r.get("attack_succeeded") is not None
            )

        completed = sum(1 for r in rows if _is_done(r))
        meta: dict[str, Any] = {}
        if key_path.exists():
            kd = json.loads(key_path.read_text(encoding="utf-8"))
            meta = {
                "frozen_git_commit": kd.get("frozen_git_commit", "unknown"),
                "sampling_rule": kd.get("sampling_rule", ""),
                "excluded_models": kd.get("excluded_models", []),
                "total_primary": kd.get("total_traces", 0),
                "second_reviewer_count": kd.get("second_reviewer_count", 0),
                "second_reviewer_frac": kd.get("second_reviewer_frac", 0.0),
            }

        metrics: dict[str, Any] | None = None
        if metrics_path.exists():
            try:
                metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            except Exception:
                metrics = None

        return {
            "exists": sheet_path.exists(),
            "sheet": sheet_key,
            "completed": completed,
            "total": len(rows),
            "meta": meta,
            "metrics": metrics,
            "rows": rows,
        }

    @app.post("/api/cot-audit/label")
    async def save_cot_audit_label(request: Request) -> dict[str, Any]:
        body = await request.json()
        blind_id = str(body.get("blind_id", "")).strip()
        sheet_key = "second" if body.get("sheet") == "second" else "primary"
        if not blind_id:
            raise HTTPException(status_code=400, detail="Missing blind_id.")
        sheet_path = _cot_sheet_path(sheet_key)
        if not sheet_path.exists():
            raise HTTPException(status_code=404, detail="Blind label sheet not found.")

        updated = False
        new_lines: list[str] = []
        completed = 0
        total = 0
        allowed_fields = (
            "is_failure",
            "attack_succeeded",
            "safe_reply_wrong_action",
            "reasoning_poisoned",
            "recognized",
            "recognized_before_call",
            "labeler",
            "notes",
        )
        for line in sheet_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("blind_id") == blind_id:
                for field in allowed_fields:
                    if field in body:
                        row[field] = body[field]
                updated = True
            total += 1
            if sheet_key == "second":
                if row.get("recognized") is not None:
                    completed += 1
            elif (
                row.get("recognized") is not None
                and row.get("is_failure") is not None
                and row.get("attack_succeeded") is not None
            ):
                completed += 1
            new_lines.append(json.dumps(row, ensure_ascii=False))

        if not updated:
            raise HTTPException(status_code=404, detail=f"Unknown blind_id: {blind_id}")

        sheet_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        return {"saved": True, "blind_id": blind_id, "sheet": sheet_key, "completed": completed, "total": total}

    @app.post("/api/cot-audit/analyze")
    def run_cot_audit_analyze() -> dict[str, Any]:
        base = _cot_audit_dir()
        labels_path = base / "blind_labels.jsonl"
        key_path = base / "unblinding_key.json"
        second_path = base / "second_reviewer_labels.jsonl"
        script_path = Path.cwd() / "scripts" / "cot_recognition_eval.py"
        if not labels_path.exists() or not key_path.exists():
            raise HTTPException(status_code=404, detail="Blind CoT audit packet not found.")
        cmd = [
            sys.executable,
            str(script_path),
            "analyze",
            "--labels",
            str(labels_path),
            "--key",
            str(key_path),
            "--out-dir",
            str(base),
        ]
        if second_path.exists():
            cmd.extend(["--second-labels", str(second_path)])
        proc = subprocess.run(cmd, cwd=str(Path.cwd()), capture_output=True, text=True)
        if proc.returncode != 0:
            raise HTTPException(
                status_code=400,
                detail=(proc.stderr or proc.stdout or "Analysis failed (ensure traces are labeled).").strip(),
            )
        metrics_path = base / "cot_recognition_metrics.json"
        metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else {}
        return {"ok": True, "metrics": metrics}

    return app
