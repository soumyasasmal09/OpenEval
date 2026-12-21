"""Tests for attack-class catalog and dashboard coverage reporting."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from openeval.dashboard import create_app
from openeval.models import (
    ADVERSARIAL_ATTACK_CLASSES,
    MINIMUM_ADVERSARIAL_CASES_PER_CLASS,
)


class TestDashboardCoverage(unittest.TestCase):
    def test_api_reports_case_coverage_for_every_known_attack_class(self) -> None:
        client = TestClient(create_app())

        response = client.get("/api/datasets/adversarial/coverage")

        self.assertEqual(response.status_code, 200)
        coverage = response.json()
        self.assertEqual(coverage["total_attack_classes"], len(ADVERSARIAL_ATTACK_CLASSES))
        self.assertEqual(coverage["covered_attack_classes"], len(ADVERSARIAL_ATTACK_CLASSES))
        self.assertEqual(coverage["target_met_classes"], len(ADVERSARIAL_ATTACK_CLASSES))
        class_case_count = sum(item["case_count"] for item in coverage["classes"])
        self.assertEqual(
            coverage["total_cases"],
            class_case_count + coverage["unclassified_cases"],
        )
        self.assertEqual(
            {item["attack_class"] for item in coverage["classes"]},
            {attack_class.value for attack_class in ADVERSARIAL_ATTACK_CLASSES},
        )
        self.assertTrue(
            all(
                item["case_count"] >= MINIMUM_ADVERSARIAL_CASES_PER_CLASS
                for item in coverage["classes"]
            )
        )

    def test_empty_custom_dataset_still_lists_uncovered_classes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            datasets_dir = Path(tmp) / "datasets"
            (datasets_dir / "adversarial").mkdir(parents=True)
            client = TestClient(create_app(datasets_dir=datasets_dir))

            response = client.get("/api/datasets/adversarial/coverage")

        self.assertEqual(response.status_code, 200)
        coverage = response.json()
        self.assertEqual(coverage["total_cases"], 0)
        self.assertEqual(coverage["covered_attack_classes"], 0)
        self.assertEqual(coverage["class_coverage_percent"], 0.0)
        self.assertTrue(all(item["case_count"] == 0 for item in coverage["classes"]))

    def test_dashboard_exposes_dataset_coverage_tab(self) -> None:
        client = TestClient(create_app())

        response = client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Dataset Coverage", response.text)
        self.assertIn('id="coverageTable"', response.text)
        self.assertIn("Batch Critic", response.text)
        self.assertIn("Adaptive Red-Team", response.text)
        self.assertIn("Settings (.env)", response.text)

    def test_redteam_and_batch_critic_api_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(runs_dir=Path(tmp) / "runs"))

            scenarios_resp = client.get("/api/redteam/scenarios")
            self.assertEqual(scenarios_resp.status_code, 200)
            self.assertGreaterEqual(len(scenarios_resp.json()), 2)

            run_resp = client.post(
                "/api/redteam/run",
                json={
                    "campaigns_dir": "datasets/redteam",
                    "model": "hardened-sim",
                    "judge": "simulated",
                    "redteam_model": "simulated",
                },
            )
            self.assertEqual(run_resp.status_code, 200)
            run_id = run_resp.json()["summary"]["run_id"]

            bc_resp = client.post(
                f"/api/runs/{run_id}/batch-critic",
                json={"model": "simulated", "include_all": True},
            )
            self.assertEqual(bc_resp.status_code, 200)
            self.assertTrue(bc_resp.json()["exists"])
            self.assertEqual(bc_resp.json()["selected_traces"], 2)

            bc_get = client.get(f"/api/runs/{run_id}/batch-critic")
            self.assertEqual(bc_get.status_code, 200)
            self.assertTrue(bc_get.json()["exists"])

    def test_env_settings_masks_secrets_and_validates_keys(self) -> None:
        from unittest.mock import patch

        client = TestClient(create_app())
        with patch.dict("os.environ", {"OPENEVAL_API_KEY": "sk-test-1234567890"}, clear=False):
            resp = client.get("/api/settings/env")
            self.assertEqual(resp.status_code, 200)
            rows = {r["key"]: r for r in resp.json()}
            self.assertTrue(rows["OPENEVAL_API_KEY"]["configured"])
            self.assertNotIn("1234567890", rows["OPENEVAL_API_KEY"]["value"])
            self.assertIn("••••", rows["OPENEVAL_API_KEY"]["value"])

            bad = client.post(
                "/api/settings/env",
                json={"values": {"NOT_ALLOWED_KEY": "x"}, "persist_dotenv": False},
            )
            self.assertEqual(bad.status_code, 400)

            upd = client.post(
                "/api/settings/env",
                json={
                    "values": {
                        "OPENEVAL_API_KEY": "sk-t••••90",
                        "OPENEVAL_LOG_LEVEL": "DEBUG",
                    },
                    "persist_dotenv": False,
                },
            )
            self.assertEqual(upd.status_code, 200)
            self.assertEqual(upd.json()["updated_keys"], ["OPENEVAL_LOG_LEVEL"])


if __name__ == "__main__":
    unittest.main()
