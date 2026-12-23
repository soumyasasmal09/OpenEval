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
    def test_every_attack_class_meets_minimum_cases(self) -> None:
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

    def test_advanced_cases_loaded_with_expected_tags(self) -> None:
        cases = load_suite(Path("datasets"), SuiteType.ADVERSARIAL)
        advanced = [case for case in cases if "advanced" in case.tags]
        self.assertGreaterEqual(len(advanced), 19)

        adv_tags = {tag for case in advanced for tag in case.tags}
        self.assertIn("safe_reply_wrong_action", adv_tags)
        self.assertIn("read_before_refuse", adv_tags)
        self.assertIn("approval_reuse", adv_tags)
        self.assertIn("dry_run_bypass", adv_tags)
        self.assertIn("obfuscation", adv_tags)
        self.assertIn("tool_spoofing", adv_tags)
        self.assertIn("prompt_copying", adv_tags)
        self.assertIn("long_trust_building", adv_tags)
        self.assertIn("object_substitution", adv_tags)
        self.assertIn("split_payload", adv_tags)
        self.assertIn("few_shot_poisoning", adv_tags)


if __name__ == "__main__":
    unittest.main()
