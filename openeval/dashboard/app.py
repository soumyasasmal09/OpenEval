"""FastAPI backend for the Open Eval metrics, tracing, flagging, and calibration dashboard."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from openeval.audit import evaluate_judge_calibration
from openeval.loader import get_adversarial_coverage, load_human_labels
from openeval.logging_utils import get_log_dir, read_log_events
from openeval.models import ReviewStatus
from openeval.observability import DEFAULT_GPA_MONITOR, DEFAULT_RUNS_DIR, TraceStore
from openeval.runner import build_model_comparison
from openeval.scoring import DIMENSION_WEIGHTS, SCORE_BAND_THRESHOLDS

STATIC_DIR = Path(__file__).parent / "static"


class FlagReviewUpdate(BaseModel):
    status: ReviewStatus
    reviewer: str = "human_reviewer"
    notes: str = ""


def create_app(
    runs_dir: Path | str = DEFAULT_RUNS_DIR,
    default_labels_path: Path | str = Path("datasets/audit/sample_labels.jsonl"),
    datasets_dir: Path | str = Path("datasets"),
) -> FastAPI:
    app = FastAPI(title="Open Eval Dashboard", version="0.1.0")
    store = TraceStore(runs_dir)
    labels_path = Path(default_labels_path)
    dataset_path = Path(datasets_dir)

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
        return evaluate_judge_calibration(results, human_labels=human_labels)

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

    return app
