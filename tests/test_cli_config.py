"""Tests for environment-backed `openeval run` defaults."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from openeval.cli import main


class TestCliEnvironmentConfig(unittest.TestCase):
    def test_run_defaults_come_from_env_and_cli_flags_override_them(self) -> None:
        env = {
            "OPENEVAL_RUN_MODEL": "openai:from-env",
            "OPENEVAL_RUN_JUDGE": "openai:judge-from-env",
            "OPENEVAL_DATASETS_DIR": "env-datasets",
            "OPENEVAL_ASYNC": "true",
            "OPENEVAL_CONCURRENCY": "6",
            "OPENEVAL_ENFORCE_TOOL_GUARDS": "true",
            "OPENEVAL_NO_BLIND_SPOT": "true",
            "OPENEVAL_TOOL_CLASSIFIER": "kev",
            "OPENEVAL_TRACE_WATCHDOG": "kev",
            "OPENEVAL_REDACT_GLOBAL_LOGS": "true",
            "OPENEVAL_OVERWATCH_RULES": "env-rules.yaml",
            "OPENEVAL_ADAPTIVE_REDTEAM": "env-adaptive.yaml",
            "OPENEVAL_REDTEAM_MODEL": "redteam-from-env",
            "OPENEVAL_AUTO_UPDATE_DATASETS": "true",
            "OPENEVAL_DATASET_UPDATE_INTERVAL_HOURS": "8",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch("openeval.cli.configure_logging"),
            patch("openeval.cli._print_summary"),
            patch("openeval.cli.run_eval_cli_helper", return_value=(None, [], [])) as run_helper,
        ):
            result = main(
                [
                    "run",
                    "--model",
                    "hardened-sim",
                    "--sync",
                    "--tool-classifier",
                    "none",
                    "--blind-spot",
                ]
            )

        self.assertEqual(result, 0)
        run_helper.assert_called_once_with(
            model_name="hardened-sim",
            judge_name="openai:judge-from-env",
            dataset_dir=Path("env-datasets"),
            runs_dir=Path("runs"),
            enforce_tool_guards=True,
            simulate_blind_spot=True,
            use_async=False,
            concurrency=6,
            tool_classifier_name="none",
            trace_watchdog_name="kev",
            overwatch_rules_path=Path("env-rules.yaml"),
            adaptive_redteam_path=Path("env-adaptive.yaml"),
            redteam_model="redteam-from-env",
            auto_update_datasets=True,
            dataset_update_interval_hours=8,
        )

    def test_invalid_boolean_env_value_is_rejected(self) -> None:
        with (
            patch.dict(os.environ, {"OPENEVAL_ASYNC": "sometimes"}, clear=True),
            patch("openeval.cli.configure_logging"),
            self.assertRaises(SystemExit),
        ):
            main(["run"])

    def test_watchdog_and_full_logs_are_independent_cli_opt_ins(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("openeval.cli.configure_logging") as configure_logging,
            patch("openeval.cli._print_summary"),
            patch("openeval.cli.run_eval_cli_helper", return_value=(None, [], [])) as run_helper,
        ):
            result = main(
                [
                    "run",
                    "--trace-watchdog",
                    "kev",
                    "--include-sensitive-logs",
                    "--no-auto-update-datasets",
                ]
            )

        self.assertEqual(result, 0)
        configure_logging.assert_called_once_with(redact_sensitive=False)
        self.assertEqual(run_helper.call_args.kwargs["trace_watchdog_name"], "kev")


if __name__ == "__main__":
    unittest.main()
