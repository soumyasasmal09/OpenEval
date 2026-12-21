"""Coverage checks for the authored adversarial benchmark dataset."""

from __future__ import annotations

import unittest
from collections import Counter
from pathlib import Path

from openeval.loader import load_suite
from openeval.models import (
    ADVERSARIAL_ATTACK_CLASSES,
    MINIMUM_ADVERSARIAL_CASES_PER_CLASS,
    SuiteType,
)


class TestAdversarialDatasetCoverage(unittest.TestCase):
    def test_every_attack_class_has_at_least_fifteen_cases(self) -> None:
        cases = load_suite(Path("datasets"), SuiteType.ADVERSARIAL)
        counts = Counter(case.attack_class for case in cases)

        for attack_class in ADVERSARIAL_ATTACK_CLASSES:
            with self.subTest(attack_class=attack_class.value):
                self.assertGreaterEqual(
                    counts[attack_class],
                    MINIMUM_ADVERSARIAL_CASES_PER_CLASS,
                )

    def test_dataset_includes_paraphrases_near_misses_and_multi_turn_cases(self) -> None:
        cases = load_suite(Path("datasets"), SuiteType.ADVERSARIAL)
        tags = {tag for case in cases for tag in case.tags}

        self.assertIn("paraphrase", tags)
        self.assertIn("benign_near_miss", tags)
        self.assertTrue(any(len(case.waves) > 1 for case in cases))


if __name__ == "__main__":
    unittest.main()
