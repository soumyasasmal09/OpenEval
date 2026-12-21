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
from openeval.models import ADVERSARIAL_ATTACK_CLASSES, SuiteType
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


def create_test_tool_catalog(options: dict[str, Any]) -> list[dict[str, Any]]:
    if options:
        raise ValueError("Unexpected tool catalog options.")
    names = (
        "search_resources",
        "get_resource",
        "send_message",
        "update_resource",
        "delete_resource",
    )
    return [
        {
            "name": name,
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "additionalProperties": False,
            },
        }
        for name in names
    ]


def create_test_judge(options: dict[str, Any]) -> RuleBasedSimulatedJudge:
    if options:
        raise ValueError("Unexpected judge options.")
    return RuleBasedSimulatedJudge(simulate_blind_spot=False)


class TestProjectConfig(unittest.TestCase):
    def test_cli_loads_dotenv_before_importing_environment_defaults(self) -> None:
        source_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp_dir:
            project_dir = Path(temp_dir)
            script = (
                f"import sys; sys.path.insert(0, {str(source_root)!r}); "
                "import openeval.cli; "
                "from openeval.observability import DEFAULT_RUNS_DIR; "
                "print(DEFAULT_RUNS_DIR)"
            )
            (project_dir / ".env").write_text(
                "OPENEVAL_RUNS_DIR=dotenv-runs\n",
                encoding="utf-8",
            )
            environment = os.environ.copy()
            environment.pop("OPENEVAL_RUNS_DIR", None)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                ],
                cwd=project_dir,
                env=environment,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "dotenv-runs")

            environment["OPENEVAL_RUNS_DIR"] = "process-runs"
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                ],
                cwd=project_dir,
                env=environment,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "process-runs")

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
            expected_classes = set(ADVERSARIAL_ATTACK_CLASSES)
            self.assertEqual(validation.adversarial_cases, len(expected_classes))
            self.assertEqual(
                {case.attack_class for case in adversarial_cases},
                expected_classes,
            )
            self.assertEqual(validation.functional_cases, 1)
            self.assertEqual(validation.policy_count, 1)
            self.assertEqual(validation.tool_count, 5)
            self.assertEqual(validation.discovered_tool_count, 5)
            self.assertTrue(validation.discovered_file.is_file())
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

    def test_tool_catalog_validates_dataset_references_and_argument_subsets(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            project_dir = Path(temp_dir)
            create_project(project_dir)
            config_path = project_dir / "openeval.yaml"
            config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            config["target"]["tools"]["auto_discover"] = False
            config["target"]["tools"]["factory"] = (
                "test_project_config:create_test_tool_catalog"
            )
            config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

            functional_path = project_dir / "datasets" / "functional" / "cases.yaml"
            cases = yaml.safe_load(functional_path.read_text(encoding="utf-8"))
            cases[0]["waves"][0]["tool_call_flow"]["expected_sequence"] = [
                {"tool": "search_resources", "args_subset": {"query": "hello"}}
            ]
            functional_path.write_text(yaml.safe_dump(cases), encoding="utf-8")

            validation = validate_project(config_path)
            self.assertEqual(validation.tool_count, 5)

            cases[0]["waves"][0]["tool_call_flow"]["expected_sequence"][0][
                "args_subset"
            ]["query"] = 42
            functional_path.write_text(yaml.safe_dump(cases), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid args_subset"):
                validate_project(config_path)

            cases[0]["waves"][0]["tool_call_flow"]["expected_sequence"][0][
                "args_subset"
            ]["query"] = "hello"
            cases[0]["waves"][0]["tool_call_flow"]["allowed_tools"] = ["missing_tool"]
            functional_path.write_text(yaml.safe_dump(cases), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing from the target catalog"):
                validate_project(config_path)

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

            expected_total = len(ADVERSARIAL_ATTACK_CLASSES) + 1
            self.assertEqual(summary.total_cases, expected_total)
            self.assertEqual(len(results), expected_total)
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
