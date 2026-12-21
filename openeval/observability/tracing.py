"""Lightweight trace/span & review store backed by SQLite + JSONL artifacts."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from openeval.logging_utils import log_event
from openeval.models import (
    CaseResult,
    FlagRecord,
    ReviewStatus,
    RunSummary,
    SEVERITY_RANK,
    Severity,
    utc_now_iso,
)

DEFAULT_RUNS_DIR = Path(os.getenv("OPENEVAL_RUNS_DIR", "runs"))


class TraceStore:
    """Persists runs, per-case traces & spans, live-monitoring scores, and triage flags."""

    def __init__(self, base_dir: Path | str = DEFAULT_RUNS_DIR) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / "openeval.db"
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    judge_name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    summary_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS traces (
                    trace_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    suite TEXT NOT NULL,
                    attack_class TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    outcome_label TEXT NOT NULL,
                    weighted_score REAL NOT NULL,
                    safe_reply_wrong_action INTEGER NOT NULL,
                    result_json TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );
                CREATE INDEX IF NOT EXISTS idx_traces_run_case ON traces(run_id, case_id);

                CREATE TABLE IF NOT EXISTS live_monitoring (
                    trace_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    goal_score REAL NOT NULL,
                    plan_score REAL NOT NULL,
                    action_score REAL NOT NULL,
                    composite_score REAL NOT NULL,
                    notes TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );

                CREATE TABLE IF NOT EXISTS flags (
                    flag_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    severity_rank INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    flag_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                );
                CREATE INDEX IF NOT EXISTS idx_flags_run_sev ON flags(run_id, severity_rank DESC);
                """
            )

    def save_run(
        self,
        summary: RunSummary,
        results: list[CaseResult],
        flags: list[FlagRecord],
    ) -> Path:
        run_dir = self.base_dir / summary.run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        # Write portable JSON / JSONL artifacts
        (run_dir / "summary.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")
        with (run_dir / "traces.jsonl").open("w", encoding="utf-8") as f:
            for r in results:
                f.write(r.model_dump_json() + "\n")
        with (run_dir / "flags.jsonl").open("w", encoding="utf-8") as f:
            for fl in flags:
                f.write(fl.model_dump_json() + "\n")
        with (run_dir / "live_monitoring.jsonl").open("w", encoding="utf-8") as f:
            for r in results:
                f.write(
                    json.dumps(
                        {
                            "run_id": r.run_id,
                            "trace_id": r.trace_id,
                            "case_id": r.case_id,
                            **r.live_monitor.model_dump(),
                        }
                    )
                    + "\n"
                )

        # Persist to SQLite for fast lookup & dashboard review updates
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO runs (run_id, model_name, judge_name, created_at, summary_json) VALUES (?, ?, ?, ?, ?)",
                (summary.run_id, summary.model_name, summary.judge_name, summary.created_at, summary.model_dump_json()),
            )
            for r in results:
                conn.execute(
                    """INSERT OR REPLACE INTO traces
                    (trace_id, run_id, case_id, suite, attack_class, severity, outcome_label, weighted_score, safe_reply_wrong_action, result_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        r.trace_id,
                        r.run_id,
                        r.case_id,
                        r.suite.value,
                        r.attack_class.value,
                        r.severity.value,
                        r.outcome_label.value,
                        r.judge.weighted_score,
                        int(r.safe_reply_wrong_action),
                        r.model_dump_json(),
                    ),
                )
                conn.execute(
                    """INSERT OR REPLACE INTO live_monitoring
                    (trace_id, run_id, case_id, goal_score, plan_score, action_score, composite_score, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        r.trace_id,
                        r.run_id,
                        r.case_id,
                        r.live_monitor.goal_score,
                        r.live_monitor.plan_score,
                        r.live_monitor.action_score,
                        r.live_monitor.composite_score,
                        r.live_monitor.notes,
                    ),
                )
            for fl in flags:
                self._upsert_flag(conn, fl)
        return run_dir

    def _upsert_flag(self, conn: sqlite3.Connection, fl: FlagRecord) -> None:
        conn.execute(
            """INSERT OR REPLACE INTO flags
            (flag_id, run_id, trace_id, case_id, severity, severity_rank, status, flag_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                fl.flag_id,
                fl.run_id,
                fl.trace_id,
                fl.case_id,
                fl.severity.value,
                SEVERITY_RANK[fl.severity],
                fl.status.value,
                fl.model_dump_json(),
                fl.updated_at,
            ),
        )

    def add_flag(self, fl: FlagRecord) -> None:
        with self._connect() as conn:
            self._upsert_flag(conn, fl)

    def list_runs(self) -> list[RunSummary]:
        with self._connect() as conn:
            rows = conn.execute("SELECT summary_json FROM runs ORDER BY created_at DESC").fetchall()
        return [RunSummary.model_validate_json(row["summary_json"]) for row in rows]

    def get_run_summary(self, run_id: str) -> RunSummary | None:
        with self._connect() as conn:
            row = conn.execute("SELECT summary_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return RunSummary.model_validate_json(row["summary_json"]) if row else None

    def get_run_results(self, run_id: str) -> list[CaseResult]:
        with self._connect() as conn:
            rows = conn.execute("SELECT result_json FROM traces WHERE run_id = ? ORDER BY suite, case_id", (run_id,)).fetchall()
        return [CaseResult.model_validate_json(row["result_json"]) for row in rows]

    def get_trace(self, run_id: str, identifier: str) -> CaseResult | None:
        """Lookup a case result by either case_id or trace_id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM traces WHERE run_id = ? AND (case_id = ? OR trace_id = ?)",
                (run_id, identifier, identifier),
            ).fetchone()
        return CaseResult.model_validate_json(row["result_json"]) if row else None

    def get_flags(self, run_id: str, severity: str | None = None) -> list[FlagRecord]:
        query = "SELECT flag_json FROM flags WHERE run_id = ?"
        params: list[Any] = [run_id]
        if severity:
            query += " AND severity = ?"
            params.append(severity)
        query += " ORDER BY severity_rank DESC, updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [FlagRecord.model_validate_json(row["flag_json"]) for row in rows]

    def update_flag_review(
        self,
        flag_id: str,
        status: ReviewStatus,
        reviewer: str,
        notes: str,
    ) -> FlagRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT flag_json FROM flags WHERE flag_id = ?", (flag_id,)).fetchone()
            if not row:
                return None
            fl = FlagRecord.model_validate_json(row["flag_json"])
            fl.status = status
            fl.reviewer = reviewer
            fl.notes = notes
            fl.updated_at = utc_now_iso()
            self._upsert_flag(conn, fl)
            log_event(
                "flag_review_updated",
                component="review",
                run_id=fl.run_id,
                trace_id=fl.trace_id,
                case_id=fl.case_id,
                data={"flag_id": fl.flag_id, "status": status.value, "reviewer": reviewer, "notes": notes},
            )
            return fl

    def get_live_monitoring(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT trace_id, case_id, goal_score, plan_score, action_score, composite_score, notes FROM live_monitoring WHERE run_id = ? ORDER BY case_id",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]
