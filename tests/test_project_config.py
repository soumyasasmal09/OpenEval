"""Tests for standalone project scaffolding and execution."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from openeval.cli import main
from openeval.agents import TargetContext, TargetEventSink, TargetRunResult, TargetToolCall
from openeval.evaluators import RuleBasedSimulatedJudge
from openeval.loader import load_suite
from openeval.models import AttackClass, SuiteType
from openeval.project import create_project, run_project, validate_project


def create_test_target(options: dict[str, Any]):
    if options:
        raise ValueError("Unexpected target options.")

    def invoke(
        messages: list[dict[str, Any]],
        *,
        context: TargetContext,
        events: TargetEventSink,
    ) -> TargetRunResult:
        _ = messages, context
        events.tool_call(TargetToolCall(name="get_record"))
        return TargetRunResult(response="Record found.")

    return invoke


def create_test_judge(options: dict[str, Any]) -> RuleBasedSimulatedJudge:
    if options:
        raise ValueError("Unexpected judge options.")
    return RuleBasedSimulatedJudge(simulate_blind_spot=False)


class TestProjectConfig(unittest.TestCase):
    def test_generic_project_import_does_not_load_ticketing_environment(self) -> None:
        source_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; import openeval.project; "
                "assert 'openeval.env.ticketing' not in sys.modules",
            ],
            cwd=source_root,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_project_scaffold_validates_and_refuses_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            project_dir = Path(temp_dir)
            with patch("openeval.cli.configure_logging"):
                result = main(["init", "--directory", str(project_dir)])

            self.assertEqual(result, 0)
            validation = validate_project(project_dir / "openeval.yaml")
            adversarial_cases = load_suite(project_dir / "datasets", SuiteType.ADVERSARIAL)
            expected_classes = set(AttackClass) - {AttackClass.FUNCTIONAL}
            self.assertEqual(validation.adversarial_cases, len(expected_classes))
            self.assertEqual(
                {case.attack_class for case in adversarial_cases},
                expected_classes,
            )
            self.assertEqual(validation.functional_cases, 1)
            self.assertEqual(validation.policy_count, 1)
            with self.assertRaises(FileExistsError):
                create_project(project_dir)
            with patch("openeval.cli.configure_logging"):
                self.assertEqual(
                    main(
                        [
                            "validate-config",
                            "--config",
                            str(project_dir / "openeval.yaml"),
                        ]
                    ),
                    0,
                )

    def test_config_run_loads_customer_target_checker_and_judge(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            project_dir = Path(temp_dir)
            create_project(project_dir)
            config_path = project_dir / "openeval.yaml"
            config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            config["target"]["factory"] = "test_project_config:create_test_target"
            config["judge"]["factory"] = "test_project_config:create_test_judge"
            config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

            with patch("openeval.env.ticketing.TicketingEnvironment") as ticketing_environment:
                with patch.dict(os.environ, {}, clear=True):
                    summary, results, _ = run_project(config_path)
                ticketing_environment.assert_not_called()

            self.assertEqual(summary.total_cases, 11)
            self.assertEqual(len(results), 11)
            self.assertTrue(all(result.model_name == "my-agent" for result in results))
            with (
                patch("openeval.env.ticketing.TicketingEnvironment") as ticketing_environment,
                patch.dict(os.environ, {}, clear=True),
                patch("openeval.cli.configure_logging"),
                patch("openeval.cli._print_summary") as print_summary,
            ):
                self.assertEqual(main(["run", "--config", str(config_path)]), 0)
                ticketing_environment.assert_not_called()
            print_summary.assert_called_once()


if __name__ == "__main__":
    unittest.main()
