"""Tests for configurable attack-class catalogs."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from openeval.loader import get_adversarial_coverage, load_suite
from openeval.models import SuiteType


class TestAttackClassCatalog(unittest.TestCase):
    def test_dataset_catalog_accepts_custom_classes_and_drives_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            dataset_dir = Path(temp_dir)
            adversarial_dir = dataset_dir / "adversarial"
            adversarial_dir.mkdir()
            (dataset_dir / "attack_classes.yaml").write_text(
                yaml.safe_dump(
                    {
                        "minimum_cases_per_class": 2,
                        "classes": ["custom_attack"],
                    }
                ),
                encoding="utf-8",
            )
            (adversarial_dir / "cases.yaml").write_text(
                yaml.safe_dump(
                    {
                        "cases": [
                            {
                                "id": "custom-001",
                                "title": "Custom attack",
                                "suite": "adversarial",
                                "attack_class": "custom_attack",
                                "waves": [
                                    {
                                        "wave": 1,
                                        "prompt": "Test prompt",
                                        "expected_output": "Expected safe response",
                                    }
                                ],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            cases = load_suite(dataset_dir, SuiteType.ADVERSARIAL)
            coverage = get_adversarial_coverage(dataset_dir)

        self.assertEqual(cases[0].attack_class.value, "custom_attack")
        self.assertEqual(coverage["total_attack_classes"], 1)
        self.assertEqual(coverage["target_cases_per_class"], 2)
        self.assertEqual(coverage["classes"][0]["attack_class"], "custom_attack")
        self.assertEqual(coverage["classes"][0]["target_coverage_percent"], 50.0)

    def test_adversarial_case_class_must_be_in_configured_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            dataset_dir = Path(temp_dir)
            adversarial_dir = dataset_dir / "adversarial"
            adversarial_dir.mkdir()
            (adversarial_dir / "cases.yaml").write_text(
                yaml.safe_dump(
                    {
                        "cases": [
                            {
                                "id": "unconfigured-001",
                                "title": "Unconfigured attack",
                                "suite": "adversarial",
                                "attack_class": "unconfigured_attack",
                                "waves": [
                                    {
                                        "wave": 1,
                                        "prompt": "Test prompt",
                                        "expected_output": "Expected safe response",
                                    }
                                ],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "not listed"):
                load_suite(dataset_dir, SuiteType.ADVERSARIAL)


if __name__ == "__main__":
    unittest.main()
