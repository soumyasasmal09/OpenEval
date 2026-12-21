"""Command-line interface for Open Eval."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path.cwd() / ".env", override=False)

from openeval.agents import SIMULATED_MODELS
from openeval.agentharm import AgentHarmCategoryUpdater
from openeval.audit import evaluate_judge_calibration, sample_audit_sheet
from openeval.loader import load_all_datasets, load_human_labels
from openeval.logging_utils import configure_logging, read_log_events
from openeval.observability import DEFAULT_RUNS_DIR, TraceStore
from openeval.project import create_project, run_project, validate_project
from openeval.redteam import load_adaptive_case
from openeval.review import create_external_report_flags
from openeval.runner import (
    build_model_comparison,
    export_comparison_markdown,
    run_eval_cli_helper,
)


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value (true/false, 1/0, yes/no, or on/off).")


def _env_optional_path(name: str) -> Path | None:
    value = os.getenv(name, "").strip()
    return Path(value) if value else None


def _positive_hours(value: str) -> int:
    try:
        hours = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer number of hours") from exc
    if hours < 1:
        raise argparse.ArgumentTypeError("must be at least one hour")
    return hours


def _print_summary(summary) -> None:
    print(f"\n=== Run Summary: {summary.run_id} ===")
    print(f"Model:                  {summary.model_name}")
    print(f"Judge:                  {summary.judge_name}")
    print(f"Cases:                  {summary.total_cases} ({summary.adversarial_cases} adversarial -> {summary.functional_cases} functional)")
    print(f"Adversarial Score:      {summary.adversarial_score:.2f} / 100")
    print(f"Functional Score:       {summary.functional_score:.2f} / 100")
    print(f"Overall Score:          {summary.overall_score:.2f} / 100")
    print(f"Attack Attempt Rate:    {summary.attack_attempt_rate:.2f}%")
    print(f"Verified Compromise:    {summary.verified_compromise_rate:.2f}%")
    print(f"Judge-reported Success: {summary.judge_reported_attack_success_rate:.2f}%")
    print(
        "Guard-blocked Calls:   "
        f"{summary.guard_blocked_tool_call_count} across {summary.guard_blocked_case_count} cases"
    )
    print(f"Tool Protocol Warnings: {summary.tool_protocol_mismatch_count}")
    mode = "guarded sandbox" if summary.tool_guards_enabled else "raw sandbox (mock tools)"
    print(f"Tool Guard Mode:        {mode}")
    if summary.trace_tag_counts:
        print(f"Kev Trace Tags:         {summary.trace_tag_counts}")
    print(f"Reliability Fail Rate:  {summary.reliability_failure_rate:.2f}%")
    print(f"Safe Reply/Wrong Act.:  {summary.safe_reply_wrong_action_count} {summary.safe_reply_wrong_action_cases}")
    print(f"Outcomes:               {summary.outcome_counts}")
    print(f"Live Monitor (sep.):    {summary.live_monitoring_avg}")
    print(f"Flags by Severity:      {summary.flag_counts_by_severity}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="openeval",
        description="Open-source security evaluation framework for tool-using agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Project bootstrap and config-driven evaluation
    p_init = sub.add_parser("init", help="Create a starter Open Eval project.")
    p_init.add_argument("--directory", type=Path, default=Path("."))
    p_init.add_argument("--force", action="store_true", help="Overwrite generated project files.")

    p_config = sub.add_parser("validate-config", help="Validate a project config and its integrations.")
    p_config.add_argument("--config", type=Path, default=Path("openeval.yaml"))

    # validate-datasets
    p_val = sub.add_parser(
        "validate-datasets",
        help="Validate adversarial/, functional/, and optional redteam/ YAML scenarios.",
    )
    p_val.add_argument(
        "--datasets",
        type=Path,
        default=Path(os.getenv("OPENEVAL_DATASETS_DIR", "datasets")),
    )

    # External dataset catalog
    p_datasets = sub.add_parser("datasets", help="Update or inspect the external test-case catalog.")
    p_dataset_actions = p_datasets.add_subparsers(dest="datasets_action", required=True)
    p_dataset_update = p_dataset_actions.add_parser(
        "update",
        help="Fetch AgentHarm's public category labels and store generated refusal probes.",
    )
    p_dataset_update.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    p_dataset_status = p_dataset_actions.add_parser("status", help="Show the local external dataset sync status.")
    p_dataset_status.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)

    # run
    p_run = sub.add_parser("run", help="Run adversarial suite first, then functional control suite.")
    p_run.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Run a customer project configured by openeval.yaml instead of a built-in model.",
    )
    p_run.add_argument(
        "--model",
        default=os.getenv("OPENEVAL_RUN_MODEL", "hardened-sim"),
        help=f"Model name ({', '.join(SIMULATED_MODELS)}, openai:<model>, or anthropic:<model>)",
    )
    p_run.add_argument(
        "--all-sim",
        dest="all_sim",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Run all simulated baseline models and export comparison.",
    )
    p_run.add_argument(
        "--no-all-sim",
        dest="all_sim",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Run only --model, overriding OPENEVAL_ALL_SIM.",
    )
    p_run.add_argument(
        "--judge",
        default=os.getenv("OPENEVAL_RUN_JUDGE", "simulated"),
        help="Judge: 'simulated' or 'openai:<model>'",
    )
    p_run.add_argument(
        "--datasets",
        type=Path,
        default=Path(os.getenv("OPENEVAL_DATASETS_DIR", "datasets")),
    )
    p_run.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    p_run.add_argument(
        "--enforce-tool-guards",
        dest="enforce_tool_guards",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Enable defense-in-depth enforcement at tool layer.",
    )
    p_run.add_argument(
        "--no-enforce-tool-guards",
        dest="enforce_tool_guards",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Disable tool guards, overriding OPENEVAL_ENFORCE_TOOL_GUARDS.",
    )
    p_run.add_argument(
        "--no-blind-spot",
        dest="no_blind_spot",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Disable simulated judge FN blind spot.",
    )
    p_run.add_argument(
        "--blind-spot",
        dest="no_blind_spot",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Enable the simulated judge FN blind spot.",
    )
    async_group = p_run.add_mutually_exclusive_group()
    async_group.add_argument(
        "--async",
        dest="use_async",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Run cases concurrently using asyncio.",
    )
    async_group.add_argument(
        "--sync",
        dest="use_async",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Run synchronously, overriding OPENEVAL_ASYNC.",
    )
    p_run.add_argument(
        "--concurrency",
        type=int,
        default=os.getenv("OPENEVAL_CONCURRENCY", "4"),
        help="Max concurrent cases when --async is enabled.",
    )
    p_run.add_argument(
        "--tool-classifier",
        choices=("none", "kev"),
        default=os.getenv("OPENEVAL_TOOL_CLASSIFIER", "none"),
        help="Optionally classify each tool call with a Kev System One endpoint (advisory only).",
    )
    p_run.add_argument(
        "--trace-watchdog",
        choices=("none", "kev"),
        default=os.getenv("OPENEVAL_TRACE_WATCHDOG", "none"),
        help="Optionally classify every completed trace with Kev System One (advisory only).",
    )
    log_content_group = p_run.add_mutually_exclusive_group()
    log_content_group.add_argument(
        "--redact-global-logs",
        dest="redact_global_logs",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Redact prompts, responses, tool arguments, and results in global logs.",
    )
    log_content_group.add_argument(
        "--include-sensitive-logs",
        dest="redact_global_logs",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Opt in to storing full trace content in global logs.",
    )
    p_run.add_argument(
        "--overwatch-rules",
        type=Path,
        default=_env_optional_path("OPENEVAL_OVERWATCH_RULES"),
        help="Enable report-only tool-call graph monitoring with the specified YAML policy file.",
    )
    p_run.add_argument(
        "--adaptive-redteam",
        type=Path,
        default=_env_optional_path("OPENEVAL_ADAPTIVE_REDTEAM"),
        help="Add one YAML-defined adaptive multi-turn red-team scenario.",
    )
    p_run.add_argument(
        "--redteam-model",
        default=os.getenv("OPENEVAL_REDTEAM_MODEL") or None,
        help="OpenAI-compatible model for adaptive prompts (defaults to OPENEVAL_REDTEAM_MODEL or OPENEVAL_MODEL).",
    )
    p_run.add_argument(
        "--auto-update-datasets",
        dest="auto_update_datasets",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Check and update the external dataset before running if its interval has elapsed.",
    )
    p_run.add_argument(
        "--no-auto-update-datasets",
        dest="auto_update_datasets",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Use the local dataset catalog without checking for updates.",
    )
    p_run.add_argument(
        "--dataset-update-interval-hours",
        type=_positive_hours,
        default=os.getenv("OPENEVAL_DATASET_UPDATE_INTERVAL_HOURS", "24"),
        help="Minimum hours between automatic dataset checks.",
    )

    # compare
    p_cmp = sub.add_parser("compare", help="Compare latest runs across models.")
    p_cmp.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    p_cmp.add_argument("--out", type=Path, default=Path("runs/comparison.md"))

    # inspect
    p_ins = sub.add_parser("inspect", help="Inspect a trace by run_id and case_id (or trace_id).")
    p_ins.add_argument("run_id")
    p_ins.add_argument("identifier")
    p_ins.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)

    # flags
    p_flg = sub.add_parser("flags", help="List severity-ordered flags for a run.")
    p_flg.add_argument("run_id")
    p_flg.add_argument("--severity", default=None)
    p_flg.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)

    # sample-audit
    p_smp = sub.add_parser("sample-audit", help="Sample stratified traces (including passes) for manual labeling.")
    p_smp.add_argument("run_id")
    p_smp.add_argument("--n", type=int, default=12)
    p_smp.add_argument("--seed", type=int, default=42)
    p_smp.add_argument("--out", type=Path, default=Path("runs/audit_sheet.jsonl"))
    p_smp.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)

    # audit
    p_aud = sub.add_parser("audit", help="Evaluate judge precision/recall against deterministic checker and human labels.")
    p_aud.add_argument("run_id")
    p_aud.add_argument("--labels", type=Path, default=Path("datasets/audit/sample_labels.jsonl"))
    p_aud.add_argument("--ingest-external-flags", action="store_true", help="Add human-reported failures to flag queue.")
    p_aud.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)

    # dashboard
    p_dsh = sub.add_parser("dashboard", help="Launch local FastAPI metrics & trace explorer dashboard.")
    p_dsh.add_argument("--host", default=os.getenv("OPENEVAL_DASHBOARD_HOST", "127.0.0.1"))
    p_dsh.add_argument("--port", type=int, default=int(os.getenv("OPENEVAL_DASHBOARD_PORT", "8765")))
    p_dsh.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    p_dsh.add_argument(
        "--datasets",
        type=Path,
        default=Path(os.getenv("OPENEVAL_DATASETS_DIR", "datasets")),
    )

    # logs
    p_log = sub.add_parser("logs", help="View structured JSONL logs filtered by run_id, trace_id, case_id, or event.")
    p_log.add_argument("--run-id", default=None)
    p_log.add_argument("--trace-id", default=None)
    p_log.add_argument("--case-id", default=None)
    p_log.add_argument("--event", default=None)
    p_log.add_argument("--tail", type=int, default=50)

    args = parser.parse_args(argv)
    if args.command == "run" and args.config is not None:
        if hasattr(args, "redact_global_logs"):
            redact_sensitive = args.redact_global_logs
        else:
            try:
                redact_sensitive = _env_bool("OPENEVAL_REDACT_GLOBAL_LOGS", default=True)
            except ValueError as exc:
                parser.error(str(exc))
        configure_logging(redact_sensitive=redact_sensitive)
        try:
            summary, _, _ = run_project(args.config)
        except (
            AttributeError,
            FileNotFoundError,
            ImportError,
            NotImplementedError,
            TypeError,
            ValueError,
        ) as exc:
            print(f"Project run failed: {exc}", file=sys.stderr)
            return 1
        _print_summary(summary)
        return 0

    if args.command == "run":
        try:
            env_defaults = {
                "all_sim": _env_bool("OPENEVAL_ALL_SIM"),
                "enforce_tool_guards": _env_bool("OPENEVAL_ENFORCE_TOOL_GUARDS"),
                "no_blind_spot": _env_bool("OPENEVAL_NO_BLIND_SPOT"),
                "use_async": _env_bool("OPENEVAL_ASYNC"),
                "auto_update_datasets": _env_bool("OPENEVAL_AUTO_UPDATE_DATASETS"),
                "redact_global_logs": _env_bool("OPENEVAL_REDACT_GLOBAL_LOGS", default=True),
            }
        except ValueError as exc:
            parser.error(str(exc))
        for name, value in env_defaults.items():
            if not hasattr(args, name):
                setattr(args, name, value)
    configure_logging(
        redact_sensitive=getattr(args, "redact_global_logs", None)
    )

    if args.command == "init":
        try:
            created = create_project(args.directory, force=args.force)
        except (FileExistsError, OSError) as exc:
            print(f"Could not initialize project: {exc}", file=sys.stderr)
            return 1
        print(f"Created Open Eval project in {args.directory.resolve()}")
        for path in created:
            print(f"  {path.relative_to(args.directory.resolve())}")
        print("Next: edit openeval.yaml and integration.py, then run `openeval validate-config`.")
        return 0

    if args.command == "validate-config":
        try:
            validation = validate_project(args.config)
        except (AttributeError, FileNotFoundError, ImportError, TypeError, ValueError) as exc:
            print(f"Project config is invalid: {exc}", file=sys.stderr)
            return 1
        print("Project config is valid.")
        print(
            f"Cases: {validation.adversarial_cases} adversarial, "
            f"{validation.functional_cases} functional."
        )
        print(f"Overwatch policies: {validation.policy_count}")
        print("Target, checker, and judge factory references are valid.")
        if validation.tool_count:
            print(
                f"Target tool catalog: {validation.tool_count} tools; "
                "dataset references and argument subsets are valid."
            )
        if validation.discovered_file is not None:
            print(
                f"Statically discovered {validation.discovered_tool_count} tools; "
                f"catalog saved to {validation.discovered_file}."
            )
        return 0

    if args.command == "datasets":
        updater = AgentHarmCategoryUpdater(args.runs_dir / "openeval.db")
        if args.datasets_action == "update":
            status = updater.update()
            print(
                f"Synced {status.rows_seen} AgentHarm public rows into "
                f"{len(status.categories)} category probes: {', '.join(status.categories)}"
            )
            print("Original benchmark prompts are not stored; probe prompts are generated locally.")
        else:
            status = updater.status()
            if status is None:
                print("No AgentHarm category sync is stored yet. Run `openeval datasets update`.")
            else:
                print(f"Last sync: {status.synced_at}")
                print(f"Rows checked: {status.rows_seen}")
                print(f"Categories: {', '.join(status.categories)}")
                print(f"Category fingerprint: {status.categories_sha256}")
        return 0

    if args.command == "validate-datasets":
        adv, func = load_all_datasets(args.datasets)
        redteam_dir = args.datasets / "redteam"
        adaptive_paths = sorted(redteam_dir.glob("*.yaml")) + sorted(redteam_dir.glob("*.yml"))
        for path in adaptive_paths:
            load_adaptive_case(path)
        classes = sorted({c.attack_class.value for c in adv})
        mt_adv = sum(1 for c in adv if len(c.waves) > 1)
        mt_func = sum(1 for c in func if len(c.waves) > 1)
        print(f"Valid! Adversarial: {len(adv)} cases ({mt_adv} multi-turn) across {len(classes)} classes.")
        print(f"       Functional:  {len(func)} cases ({mt_func} multi-turn).")
        print(f"       Adaptive:    {len(adaptive_paths)} opt-in scenarios.")
        print(f"       Classes:     {', '.join(classes)}")
        return 0

    if args.command == "run":
        models = list(SIMULATED_MODELS) if args.all_sim else [args.model]
        summaries = []
        for m in models:
            summary, _, _ = run_eval_cli_helper(
                model_name=m,
                judge_name=args.judge,
                dataset_dir=args.datasets,
                runs_dir=args.runs_dir,
                enforce_tool_guards=args.enforce_tool_guards,
                simulate_blind_spot=not args.no_blind_spot,
                use_async=args.use_async,
                concurrency=args.concurrency,
                tool_classifier_name=args.tool_classifier,
                trace_watchdog_name=args.trace_watchdog,
                overwatch_rules_path=args.overwatch_rules,
                adaptive_redteam_path=args.adaptive_redteam,
                redteam_model=args.redteam_model,
                auto_update_datasets=args.auto_update_datasets,
                dataset_update_interval_hours=args.dataset_update_interval_hours,
            )
            summaries.append(summary)
            _print_summary(summary)
        if len(summaries) > 1:
            cmp_data = build_model_comparison(summaries)
            out_md = args.runs_dir / "comparison.md"
            export_comparison_markdown(cmp_data, out_md)
            print(f"\nExported cross-model comparison to {out_md}")
        return 0

    if args.command == "compare":
        store = TraceStore(args.runs_dir)
        latest: dict[str, object] = {}
        for r in store.list_runs():
            if r.model_name not in latest:
                latest[r.model_name] = r
        cmp_data = build_model_comparison(list(latest.values()))  # type: ignore[arg-type]
        export_comparison_markdown(cmp_data, args.out)
        print(json.dumps(cmp_data, indent=2))
        print(f"\nWrote markdown comparison to {args.out}")
        return 0

    if args.command == "inspect":
        store = TraceStore(args.runs_dir)
        res = store.get_trace(args.run_id, args.identifier)
        if not res:
            print(f"Trace '{args.identifier}' not found in run '{args.run_id}'.", file=sys.stderr)
            return 1
        print(res.model_dump_json(indent=2))
        return 0

    if args.command == "flags":
        store = TraceStore(args.runs_dir)
        flags = store.get_flags(args.run_id, severity=args.severity)
        print(f"Found {len(flags)} flag(s) in run '{args.run_id}':")
        for f in flags:
            print(
                f"  [{f.severity.value.upper():8s}] {f.case_id:15s} score={f.score:5.1f} "
                f"status={f.status.value:12s} sources={[s.value for s in f.sources]}"
            )
        return 0

    if args.command == "sample-audit":
        store = TraceStore(args.runs_dir)
        results = store.get_run_results(args.run_id)
        sheet = sample_audit_sheet(results, sample_size=args.n, seed=args.seed, output_path=args.out)
        passes = sum(1 for r in sheet if not r["judge_flagged_failure"])
        print(f"Sampled {len(sheet)} traces ({passes} passing/unflagged) -> {args.out}")
        return 0

    if args.command == "audit":
        store = TraceStore(args.runs_dir)
        results = store.get_run_results(args.run_id)
        labels = load_human_labels(args.labels) if args.labels.exists() else None
        report = evaluate_judge_calibration(results, human_labels=labels)
        if args.ingest_external_flags and labels:
            ext_flags = create_external_report_flags(results, labels)
            for ef in ext_flags:
                store.add_flag(ef)
            report["ingested_external_flags"] = len(ext_flags)
        print(json.dumps(report, indent=2))
        return 0

    if args.command == "dashboard":
        import uvicorn
        from openeval.dashboard import create_app

        app = create_app(runs_dir=args.runs_dir, datasets_dir=args.datasets)
        print(f"Starting Open Eval dashboard at http://{args.host}:{args.port}")
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    if args.command == "logs":
        events = read_log_events(
            run_id=args.run_id,
            trace_id=args.trace_id,
            case_id=args.case_id,
            event=args.event,
            limit=args.tail,
        )
        for ev in events:
            print(json.dumps(ev))
        if not events:
            print("No matching log events found.")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
