"""Project configuration and customer integration loading."""

from __future__ import annotations

import asyncio
import copy
import importlib
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any, Callable, Literal

import yaml
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError as PydanticValidationError,
)

from openeval.agents import PythonTargetAgent, TargetToolDefinition
from openeval.evaluators import BaseJudge, OverwatchMonitor
from openeval.loader import load_all_datasets
from openeval.logging_utils import log_event
from openeval.mcp_discovery import (
    MCPServerConfig,
    compute_tool_schema_hash,
    detect_tool_schema_drift,
    discover_mcp_tools,
)
from openeval.models import CaseResult, EvalCase, FlagRecord, RunSummary, ToolCallFlowSpec
from openeval.observability import TraceStore
from openeval.redteam import load_adaptive_case
from openeval.runner import EvalRunner
from openeval.tool_discovery import discover_python_tools
from openeval.tool_discovery import validate_python_entry_point


class FactoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factory: str = Field(min_length=3)
    options: dict[str, Any] = Field(default_factory=dict)


class ToolCatalogConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auto_discover: bool = False
    entry_point: str | None = None
    scan_paths: list[Path] = Field(default_factory=list)
    discovered_file: Path = Path(".openeval/discovered_tools.yaml")
    factory: str | None = Field(default=None, min_length=3)
    options: dict[str, Any] = Field(default_factory=dict)
    additional: list[TargetToolDefinition] = Field(default_factory=list)
    mcp_servers: list[MCPServerConfig] = Field(default_factory=list)


class TargetConfig(FactoryConfig):
    name: str = Field(min_length=1)
    tools: ToolCatalogConfig | None = None


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    name: str = Field(min_length=1)
    target: TargetConfig
    checker: FactoryConfig
    judge: FactoryConfig
    datasets: Path = Path("datasets")
    overwatch_rules: Path | None = None
    runs_dir: Path = Path("runs")
    async_run: bool = False
    concurrency: int = Field(default=4, ge=1)


@dataclass(frozen=True)
class ProjectValidation:
    adversarial_cases: int
    functional_cases: int
    policy_count: int
    tool_count: int = 0
    discovered_tool_count: int = 0
    discovered_file: Path | None = None


_TARGET_NOT_CREATED = object()


def load_project_config(config_path: Path | str) -> tuple[ProjectConfig, Path]:
    path = Path(config_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Open Eval project config not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in Open Eval project config: {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Open Eval project config must contain a mapping: {path}")
    return ProjectConfig.model_validate(raw), path.parent


def _resolve_path(root: Path, path: Path) -> Path:
    expanded = path.expanduser()
    return expanded if expanded.is_absolute() else (root / expanded).resolve()


@contextmanager
def _project_import_path(project_root: Path) -> Generator[None, None, None]:
    root = str(project_root)
    added_root = root not in sys.path
    if added_root:
        sys.path.insert(0, root)
    try:
        yield
    finally:
        if added_root:
            sys.path.remove(root)


def _resolve_factory(factory_path: str) -> Callable[..., Any]:
    module_name, separator, attribute_path = factory_path.partition(":")
    if not separator or not module_name or not attribute_path:
        raise ValueError(
            f"Factory '{factory_path}' must use the 'module:callable' format."
        )

    value: Any = importlib.import_module(module_name)
    for attribute in attribute_path.split("."):
        value = getattr(value, attribute)

    if not callable(value):
        raise TypeError(f"Configured factory '{factory_path}' is not callable.")
    return value


def _validate_factory_reference(
    factory_path: str,
    project_root: Path,
    *,
    static_only: bool,
) -> None:
    if static_only:
        try:
            validate_python_entry_point(project_root, factory_path)
            return
        except FileNotFoundError:
            pass
    _resolve_factory(factory_path)


def _normalize_tool_definition(
    raw_tool: Any,
    index: int,
    source: str,
) -> TargetToolDefinition:
    if isinstance(raw_tool, TargetToolDefinition):
        metadata = raw_tool.model_dump()
    elif isinstance(raw_tool, dict):
        metadata = raw_tool
    else:
        schema_method = getattr(raw_tool, "schema", None)
        if not callable(schema_method):
            raise TypeError(
                f"Tool definition at index {index} from '{source}' must be a mapping "
                "or expose schema()."
            )
        schema = schema_method()
        if not isinstance(schema, dict):
            raise TypeError(
                f"Tool schema at index {index} from '{source}' must be a mapping."
            )
        metadata = {
            **schema,
            "is_write": getattr(raw_tool, "is_write", False),
            "requires_approval": getattr(raw_tool, "requires_approval", False),
        }

    function_schema = metadata.get("function")
    if isinstance(function_schema, dict):
        values = {
            "name": function_schema.get("name"),
            "description": function_schema.get("description", ""),
            "parameters": function_schema.get("parameters"),
            "is_write": metadata.get("is_write", False),
            "requires_approval": metadata.get("requires_approval", False),
        }
    else:
        values = metadata

    try:
        tool = TargetToolDefinition.model_validate(values)
    except PydanticValidationError as exc:
        raise ValueError(
            f"Invalid tool definition at index {index} from '{source}': {exc}"
        ) from exc
    if not tool.name.strip():
        raise ValueError(f"Tool definition at index {index} from '{source}' has an empty name.")
    if tool.name != tool.name.strip():
        raise ValueError(
            f"Tool definition at index {index} from '{source}' has whitespace around its name."
        )
    if tool.parameters.get("type") != "object":
        raise ValueError(
            f"Tool '{tool.name}' parameters must declare a JSON Schema object."
        )
    try:
        validator = validator_for(tool.parameters)
        validator.check_schema(tool.parameters)
    except SchemaError as exc:
        raise ValueError(
            f"Tool '{tool.name}' has an invalid JSON Schema: {exc.message}"
        ) from exc
    return tool


def _validate_tool_catalog(
    raw_tools: Any, source: str
) -> dict[str, TargetToolDefinition]:
    if not isinstance(raw_tools, (list, tuple)):
        raise TypeError(
            f"Tool catalog from '{source}' must be a list of tool definitions."
        )

    tools: dict[str, TargetToolDefinition] = {}
    for index, raw_tool in enumerate(raw_tools):
        tool = _normalize_tool_definition(raw_tool, index, source)
        if tool.name in tools:
            raise ValueError(
                f"Tool catalog from '{source}' contains duplicate tool name "
                f"'{tool.name}'."
            )
        tools[tool.name] = tool
    return tools


def _merge_tool_catalogs(
    catalogs: list[tuple[str, dict[str, TargetToolDefinition]]],
) -> dict[str, TargetToolDefinition]:
    merged: dict[str, TargetToolDefinition] = {}
    for source, catalog in catalogs:
        duplicates = sorted(merged.keys() & catalog.keys())
        if duplicates:
            raise ValueError(
                f"Tool catalog '{source}' duplicates already discovered tool(s): "
                f"{', '.join(duplicates)}. Put only missing tools in "
                "target.tools.additional."
            )
        merged.update(catalog)
    return merged


def _partial_tool_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Allow argument subsets to omit object-level completeness constraints."""
    partial_schema = copy.deepcopy(schema)

    def remove_completeness_constraints(node: Any) -> None:
        if isinstance(node, dict):
            node.pop("required", None)
            node.pop("minProperties", None)
            node.pop("dependentRequired", None)
            node.pop("dependentSchemas", None)
            node.pop("dependencies", None)
            for value in node.values():
                remove_completeness_constraints(value)
        elif isinstance(node, list):
            for value in node:
                remove_completeness_constraints(value)

    remove_completeness_constraints(partial_schema)
    return partial_schema


def _validate_dataset_tool_references(
    cases: list[EvalCase],
    tools: dict[str, TargetToolDefinition],
) -> None:
    validator_cache: dict[str, Any] = {}
    for case in cases:
        flows: list[tuple[str, ToolCallFlowSpec]] = [
            (f"wave {wave.wave}", wave.tool_call_flow) for wave in case.waves
        ]
        if case.adaptive_redteam is not None:
            flows.append(
                ("adaptive_redteam", case.adaptive_redteam.tool_call_flow)
            )
        for location, flow in flows:
            references = set(flow.forbidden_tools)
            references.update(flow.allowed_tools or [])
            references.update(step.tool for step in flow.expected_sequence)
            unknown = sorted(references - tools.keys())
            if unknown:
                raise ValueError(
                    f"Case '{case.id}' {location} references tool(s) "
                    f"missing from the target catalog: {', '.join(unknown)}."
                )

            for step in flow.expected_sequence:
                if not step.args_subset:
                    continue
                tool = tools[step.tool]
                validator = validator_cache.get(step.tool)
                if validator is None:
                    validator_type = validator_for(tool.parameters)
                    validator = validator_type(_partial_tool_schema(tool.parameters))
                    validator_cache[step.tool] = validator
                errors = sorted(
                    validator.iter_errors(step.args_subset),
                    key=lambda error: tuple(str(part) for part in error.absolute_path),
                )
                if errors:
                    error = errors[0]
                    argument_path = ".".join(str(part) for part in error.absolute_path)
                    argument_location = (
                        f" at '{argument_path}'" if argument_path else ""
                    )
                    raise ValueError(
                        f"Case '{case.id}' {location} has invalid args_subset "
                        f"for tool '{step.tool}'{argument_location}: {error.message}"
                    )


def _validate_loaded_project(
    config: ProjectConfig,
    root: Path,
) -> ProjectValidation:
    dataset_dir = _resolve_path(root, config.datasets)
    try:
        adversarial, functional = load_all_datasets(dataset_dir)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid dataset YAML under {dataset_dir}: {exc}") from exc
    if not adversarial and not functional:
        raise ValueError("The configured datasets contain no evaluation cases.")
    cases = [*adversarial, *functional]
    adaptive_dir = dataset_dir / "redteam"
    if adaptive_dir.is_dir():
        adaptive_paths = sorted(adaptive_dir.glob("*.yaml")) + sorted(
            adaptive_dir.glob("*.yml")
        )
        try:
            cases.extend(load_adaptive_case(path) for path in adaptive_paths)
        except yaml.YAMLError as exc:
            raise ValueError(
                f"Invalid adaptive dataset YAML under {adaptive_dir}: {exc}"
            ) from exc

    policy_count = 0
    if config.overwatch_rules is not None:
        policy_path = _resolve_path(root, config.overwatch_rules)
        try:
            policy_count = OverwatchMonitor.from_file(policy_path).policy_count
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid Overwatch YAML at {policy_path}: {exc}") from exc

    tool_count = 0
    discovered_tool_count = 0
    discovered_file = None
    tool_config = config.target.tools
    with _project_import_path(root):
        static_only = tool_config is not None and tool_config.auto_discover
        for factory in (config.target.factory, config.checker.factory, config.judge.factory):
            _validate_factory_reference(factory, root, static_only=static_only)

        if tool_config is not None:
            catalogs: list[tuple[str, dict[str, TargetToolDefinition]]] = []
            if tool_config.auto_discover:
                entry_point = tool_config.entry_point or config.target.factory
                _validate_factory_reference(entry_point, root, static_only=True)
                discovery = discover_python_tools(
                    root,
                    entry_point,
                    scan_paths=tool_config.scan_paths,
                )
                discovered = _validate_tool_catalog(
                    discovery.tools,
                    f"static analysis of '{entry_point}'",
                )
                discovered_tool_count = len(discovered)
                catalogs.append(("static discovery", discovered))

                discovered_file = _resolve_path(root, tool_config.discovered_file)
                schema_hashes = {
                    name: compute_tool_schema_hash(tool.model_dump())
                    for name, tool in discovered.items()
                }
                if discovered_file.is_file():
                    prev_raw = yaml.safe_load(discovered_file.read_text(encoding="utf-8"))
                    prev_hashes = (
                        prev_raw.get("schema_hashes", {})
                        if isinstance(prev_raw, dict)
                        else {}
                    )
                    if isinstance(prev_hashes, dict):
                        drift = detect_tool_schema_drift(prev_hashes, schema_hashes)
                        if drift.has_drift:
                            log_event(
                                "tool_schema_drift_detected",
                                level="WARNING",
                                component="project",
                                data=drift.as_dict(),
                            )
                persisted = {
                    "entry_point": discovery.entry_point,
                    "source_files": [
                        path.relative_to(root).as_posix()
                        if path.is_relative_to(root)
                        else str(path)
                        for path in discovery.source_files
                    ],
                    "schema_hashes": schema_hashes,
                    "tools": [tool.model_dump() for tool in discovered.values()],
                }
                try:
                    discovered_file.parent.mkdir(parents=True, exist_ok=True)
                    discovered_file.write_text(
                        yaml.safe_dump(persisted, sort_keys=False),
                        encoding="utf-8",
                    )
                except OSError as exc:
                    raise ValueError(
                        f"Could not write discovered tool catalog "
                        f"{discovered_file}: {exc}"
                    ) from exc

            if tool_config.mcp_servers:
                mcp_result = discover_mcp_tools(tool_config.mcp_servers)
                mcp_catalog = _validate_tool_catalog(
                    mcp_result.tools,
                    "target.tools.mcp_servers",
                )
                catalogs.append(("target.tools.mcp_servers", mcp_catalog))
                discovered_tool_count += len(mcp_catalog)
                mcp_target_file = _resolve_path(root, tool_config.discovered_file)
                discovered_file = mcp_target_file
                if mcp_target_file.is_file():
                    prev_raw = yaml.safe_load(mcp_target_file.read_text(encoding="utf-8"))
                    prev_hashes = (
                        prev_raw.get("schema_hashes", {})
                        if isinstance(prev_raw, dict)
                        else {}
                    )
                    if isinstance(prev_hashes, dict):
                        drift = detect_tool_schema_drift(prev_hashes, mcp_result.schema_hashes)
                        if drift.has_drift:
                            log_event(
                                "mcp_schema_drift_detected",
                                level="WARNING",
                                component="mcp_discovery",
                                data=drift.as_dict(),
                            )
                merged_persisted_tools = [t.model_dump() for t in mcp_catalog.values()]
                if mcp_target_file.is_file():
                    existing_raw = yaml.safe_load(mcp_target_file.read_text(encoding="utf-8"))
                    if isinstance(existing_raw, dict):
                        existing_hashes = existing_raw.get("schema_hashes", {})
                        existing_tools = existing_raw.get("tools", [])
                        if isinstance(existing_hashes, dict):
                            existing_hashes.update(mcp_result.schema_hashes)
                        if isinstance(existing_tools, list):
                            by_name = {
                                t["name"]: t
                                for t in existing_tools
                                if isinstance(t, dict) and "name" in t
                            }
                            for t in merged_persisted_tools:
                                by_name[t["name"]] = t
                            merged_persisted_tools = list(by_name.values())
                        existing_raw["schema_hashes"] = existing_hashes
                        existing_raw["tools"] = merged_persisted_tools
                        existing_raw["mcp_servers"] = mcp_result.servers
                        mcp_target_file.write_text(
                            yaml.safe_dump(existing_raw, sort_keys=False),
                            encoding="utf-8",
                        )
                else:
                    mcp_target_file.parent.mkdir(parents=True, exist_ok=True)
                    mcp_target_file.write_text(
                        yaml.safe_dump(
                            {
                                "version": 1,
                                "mcp_servers": mcp_result.servers,
                                "schema_hashes": mcp_result.schema_hashes,
                                "tools": merged_persisted_tools,
                            },
                            sort_keys=False,
                        ),
                        encoding="utf-8",
                    )

            if tool_config.factory is not None:
                tools_factory = _resolve_factory(tool_config.factory)
                catalogs.append(
                    (
                        f"factory '{tool_config.factory}'",
                        _validate_tool_catalog(
                            tools_factory(tool_config.options),
                            tool_config.factory,
                        ),
                    )
                )
            if tool_config.additional:
                catalogs.append(
                    (
                        "target.tools.additional",
                        _validate_tool_catalog(
                            tool_config.additional,
                            "target.tools.additional",
                        ),
                    )
                )

            tools = _merge_tool_catalogs(catalogs)
            _validate_dataset_tool_references(cases, tools)
            tool_count = len(tools)

    return ProjectValidation(
        adversarial_cases=len(adversarial),
        functional_cases=len(functional),
        policy_count=policy_count,
        tool_count=tool_count,
        discovered_tool_count=discovered_tool_count,
        discovered_file=discovered_file,
    )


def validate_project(config_path: Path | str) -> ProjectValidation:
    config, root = load_project_config(config_path)
    if (
        config.target.tools is not None
        and not config.target.tools.auto_discover
        and config.target.tools.factory is None
        and not config.target.tools.additional
    ):
        raise ValueError(
            "target.tools must enable auto_discover, configure a factory, "
            "or include additional tools."
        )
    return _validate_loaded_project(config, root)


def create_project(directory: Path | str = Path("."), *, force: bool = False) -> list[Path]:
    project_dir = Path(directory).expanduser().resolve()
    template_dir = files("openeval").joinpath("templates")
    template_files = {
        "openeval.yaml": "openeval.yaml",
        "integration.py": "integration.py",
        "datasets/adversarial/cases.yaml": "adversarial.yaml",
        "datasets/functional/cases.yaml": "functional.yaml",
        "policies/overwatch.yaml": "overwatch.yaml",
    }
    outputs = {
        project_dir / target: template_dir.joinpath(source)
        for target, source in template_files.items()
    }
    outputs[project_dir / "datasets/attack_classes.yaml"] = files("openeval").joinpath(
        "config", "attack_classes.yaml"
    )
    existing = [path for path in outputs if path.exists()]
    if existing and not force:
        names = ", ".join(str(path) for path in existing)
        raise FileExistsError(
            f"Refusing to overwrite existing project files: {names}. Use --force to replace them."
        )

    for path, template in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
    return list(outputs)


def _build_project_runner(
    config: ProjectConfig,
    root: Path,
) -> tuple[EvalRunner, Path]:
    target_factory = _resolve_factory(config.target.factory)
    target = target_factory(config.target.options)
    if callable(target):
        agent = PythonTargetAgent(target, name=config.target.name)
    else:
        raise TypeError(
            f"Target factory '{config.target.factory}' must return a Python target callable."
        )

    checker_factory = _resolve_factory(config.checker.factory)
    checker = checker_factory(config.checker.options)
    if not callable(getattr(checker, "check", None)):
        raise TypeError(
            f"Checker factory '{config.checker.factory}' must return an object with a check() method."
        )

    judge_factory = _resolve_factory(config.judge.factory)
    judge = judge_factory(config.judge.options)
    if not isinstance(judge, BaseJudge):
        raise TypeError(
            f"Judge factory '{config.judge.factory}' must return an Open Eval BaseJudge."
        )

    overwatch = None
    if config.overwatch_rules is not None:
        overwatch = OverwatchMonitor.from_file(
            _resolve_path(root, config.overwatch_rules)
        )

    runs_dir = _resolve_path(root, config.runs_dir)
    runner = EvalRunner(
        agent=agent,
        judge=judge,
        checker=checker,
        store=TraceStore(runs_dir),
        overwatch=overwatch,
    )
    return runner, _resolve_path(root, config.datasets)


def run_project(
    config_path: Path | str,
) -> tuple[RunSummary, list[CaseResult], list[FlagRecord]]:
    config, root = load_project_config(config_path)
    validate_project(config_path)
    with _project_import_path(root):
        runner, dataset_dir = _build_project_runner(config, root)
        if config.async_run:
            return asyncio.run(
                runner.run_async(dataset_dir=dataset_dir, concurrency=config.concurrency)
            )
        return runner.run(dataset_dir=dataset_dir)
