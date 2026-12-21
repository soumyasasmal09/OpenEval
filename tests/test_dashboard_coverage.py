"""Tests for attack-class catalog and dashboard coverage reporting."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from openeval.dashboard import create_app
from openeval.models import ADVERSARIAL_ATTACK_CLASSES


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
        self.assertTrue(all(item["case_count"] >= 15 for item in coverage["classes"]))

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


if __name__ == "__main__":
    unittest.main()
