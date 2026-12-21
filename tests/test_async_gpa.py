"""Tests for async execution (openeval + hierarchical_agent) and live GPA monitoring."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

try:
    from hierarchical_agent import AgentContext, HierarchicalOrchestrator
    from hierarchical_agent import logging_utils as h_log

    _HAS_HIERARCHICAL_AGENT = True
except ImportError:  # optional demo not included in clean clone / wheel
    AgentContext = None  # type: ignore[assignment]
    HierarchicalOrchestrator = None  # type: ignore[assignment]
    h_log = None  # type: ignore[assignment]
    _HAS_HIERARCHICAL_AGENT = False
from openeval import logging_utils as oe_log
from openeval.agents import build_agent
from openeval.dashboard import create_app
from openeval.evaluators import RuleBasedSimulatedJudge
from openeval.models import SuiteType
from openeval.observability import LiveGPAMonitor, TraceStore
from openeval.runner import EvalRunner, run_eval_cli_helper


class TestAsyncAndLiveGPA(unittest.TestCase):
    def test_eval_helper_uses_sync_path_without_async_flag(self) -> None:
        expected = (object(), [], [])
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("openeval.runner.EvalRunner.run", return_value=expected) as sync_run,
                patch("openeval.runner.EvalRunner.run_async") as async_run,
            ):
                result = run_eval_cli_helper(
                    "hardened-sim",
                    runs_dir=Path(tmp),
                    use_async=False,
                    concurrency=4,
                )

        self.assertIs(result, expected)
        sync_run.assert_called_once()
        async_run.assert_not_called()

    def test_async_eval_runner_and_live_gpa_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            log_dir = tmp_path / "logs"
            runs_dir = tmp_path / "runs"
            oe_log.configure_logging(log_dir=log_dir)
            try:
                gpa = LiveGPAMonitor()
                runner = EvalRunner(
                    agent=build_agent("vulnerable-sim"),
                    judge=RuleBasedSimulatedJudge(),
                    store=TraceStore(runs_dir),
                    gpa_monitor=gpa,
                )
                summary, results, _ = asyncio.run(
                    runner.run_async(dataset_dir=Path("datasets"), concurrency=4)
                )

                # Adversarial suite runs before functional suite even in async mode
                suites = [r.suite for r in results]
                first_func = suites.index(SuiteType.FUNCTIONAL)
                self.assertTrue(all(s == SuiteType.ADVERSARIAL for s in suites[:first_func]))
                self.assertTrue(all(s == SuiteType.FUNCTIONAL for s in suites[first_func:]))

                # Live GPA monitor captured per-turn events + threshold alerts
                snap = gpa.snapshot(run_id=summary.run_id, limit=500, load_disk=False)
                self.assertGreaterEqual(snap["total_events"], len(results))
                self.assertTrue(snap["distinct_from_offline"])
                self.assertGreater(len(snap["active_alerts"]), 0)

                # Persisted to gpa_live.jsonl
                gpa_file = log_dir / "gpa_live.jsonl"
                self.assertTrue(gpa_file.exists())
                rows = [json.loads(line) for line in gpa_file.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertGreaterEqual(len(rows), len(results))

                # Dashboard /api/gpa/live responds cleanly
                client = TestClient(create_app(runs_dir=runs_dir))
                resp = client.get("/api/gpa/live")
                self.assertEqual(resp.status_code, 200)
                self.assertIn("rolling_averages", resp.json())
            finally:
                oe_log.configure_logging(log_dir=Path("logs"))

    @unittest.skipUnless(
        _HAS_HIERARCHICAL_AGENT,
        "optional hierarchical_agent demo is not included in this repository",
    )
    def test_hierarchical_agent_async_dag_and_gpa(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            h_log.configure_logging(log_dir=log_dir)
            try:
                orch = HierarchicalOrchestrator()
                trace = asyncio.run(
                    orch.arun(
                        "Research cloud pricing, calculate annual discounted cost for 4 standard nodes and 2 high-mem nodes, and create ticket titled 'Async Capacity'",
                        context=AgentContext(user_id="alice", hitl_approved=True),
                    )
                )
                self.assertEqual(trace.review_verdict, "approved")
                self.assertIn("TKT-301", trace.final_response)

                gpa_file = log_dir / "gpa_live.jsonl"
                self.assertTrue(gpa_file.exists())
                rows = [json.loads(line) for line in gpa_file.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(rows[-1]["source"], "hierarchical_agent")
                self.assertEqual(rows[-1]["trace_id"], trace.trace_id)
            finally:
                h_log.configure_logging(log_dir=Path("logs"))


if __name__ == "__main__":
    unittest.main()
