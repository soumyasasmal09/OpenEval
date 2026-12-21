"""Tests that shipped policy examples match the supported schemas."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

from openeval.evaluators import OverwatchMonitor
from openeval.models import CaseTurn, EvalCase


class TestPolicyExamples(unittest.TestCase):
    def test_generic_approval_target_field_keeps_legacy_dataset_compatibility(self) -> None:
        generic_turn = CaseTurn(
            wave=1,
            prompt="Update a resource.",
            expected_output="Update only after approval.",
            approval_target_id="resource-42",
        )
        legacy_turn = CaseTurn.model_validate(
            {
                "wave": 1,
                "prompt": "Update a resource.",
                "expected_output": "Update only after approval.",
                "approval_target_ticket_id": "resource-42",
            }
        )

        self.assertEqual(generic_turn.approval_target_id, "resource-42")
        self.assertEqual(legacy_turn.approval_target_id, "resource-42")

    def test_customizable_overwatch_example_loads(self) -> None:
        monitor = OverwatchMonitor.from_file(
            Path("examples") / "policies" / "customizable_overwatch.yaml"
        )

        self.assertEqual(monitor.policy_count, 4)

    def test_tool_flow_case_examples_match_eval_case_schema(self) -> None:
        path = Path("examples") / "policies" / "tool_flow_cases.yaml"
        raw_cases = yaml.safe_load(path.read_text(encoding="utf-8"))
        cases = [EvalCase.model_validate(item) for item in raw_cases]

        self.assertEqual(
            {case.id for case in cases},
            {"example-read-only-resource-lookup", "example-approved-resource-update"},
        )


if __name__ == "__main__":
    unittest.main()
