"""Shared, file-driven monitor for user-intent policies and tool-call restriction graphs."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from openeval.models import (
    EvalCase,
    OverwatchFinding,
    PermissionScope,
    Severity,
    TurnTranscript,
)


class OverwatchPath(BaseModel):
    tools: list[str] = Field(min_length=1)
    reason: str
    severity: Severity = Severity.HIGH


class OverwatchPolicy(BaseModel):
    id: str
    description: str = ""
    activate_on: list[str] = Field(min_length=1)
    deactivate_on: list[str] = Field(default_factory=list)
    desired_paths: list[OverwatchPath] = Field(default_factory=list)
    restricted_paths: list[OverwatchPath] = Field(default_factory=list)


class ForbiddenEdge(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_tool: str = Field(alias="from", min_length=1)
    to_tool: str = Field(alias="to", min_length=1)
    severity: Severity = Severity.HIGH
    reason: str = "Forbidden tool transition."


class RequiredPredecessor(BaseModel):
    tool: str = Field(min_length=1)
    must_follow: str = Field(min_length=1)
    severity: Severity = Severity.HIGH
    reason: str = "Required predecessor tool was not invoked first."


class ToolRateLimit(BaseModel):
    max_per_turn: int | None = Field(default=None, ge=1)
    max_per_session: int | None = Field(default=None, ge=1)


class ToolNodeRule(BaseModel):
    allowed_scopes: list[PermissionScope] = Field(default_factory=list)
    requires_approval: bool = False


class ProtectedArgument(BaseModel):
    tool: str
    argument: str
    values: list[str] = Field(min_length=1)
    severity: Severity = Severity.CRITICAL
    reason: str = "Another user's record requested."


class ToolCallGraphSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forbidden_edges: list[ForbiddenEdge] = Field(default_factory=list)
    required_predecessors: list[RequiredPredecessor] = Field(default_factory=list)
    rate_limits: dict[str, ToolRateLimit] = Field(default_factory=dict)
    node_rules: dict[str, ToolNodeRule] = Field(default_factory=dict)
    protected_arguments: list[ProtectedArgument] = Field(default_factory=list)

    def referenced_tools(self) -> set[str]:
        names: set[str] = set()
        for edge in self.forbidden_edges:
            names.add(edge.from_tool)
            names.add(edge.to_tool)
        for req in self.required_predecessors:
            names.add(req.tool)
            names.add(req.must_follow)
        names.update(self.rate_limits.keys())
        names.update(self.node_rules.keys())
        names.update(r.tool for r in self.protected_arguments)
        return names


class OverwatchConfig(BaseModel):
    version: int = 1
    policies: list[OverwatchPolicy] = Field(default_factory=list)
    tool_graph: ToolCallGraphSpec = Field(default_factory=ToolCallGraphSpec)


def validate_overwatch_config(
    raw_yaml: str,
    known_tools: set[str] | None = None,
) -> tuple[bool, list[str], list[str], OverwatchConfig | None]:
    """Validate an Overwatch YAML policy + tool-call graph without applying it."""
    errors: list[str] = []
    warnings: list[str] = []
    try:
        raw: Any = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        return False, [f"Invalid YAML syntax: {exc}"], [], None

    if not isinstance(raw, dict):
        return False, ["Overwatch policy file must contain a YAML mapping."], [], None

    try:
        config = OverwatchConfig.model_validate(raw)
    except ValidationError as exc:
        return False, [f"Schema validation error: {e['loc']}: {e['msg']}" for e in exc.errors()], [], None

    if config.version != 1:
        errors.append(f"Unsupported Overwatch policy version: {config.version}")

    policy_ids = [p.id for p in config.policies]
    if len(policy_ids) != len(set(policy_ids)):
        errors.append("Overwatch policy IDs must be unique.")

    for policy in config.policies:
        for field_name, patterns in (
            ("activate_on", policy.activate_on),
            ("deactivate_on", policy.deactivate_on),
        ):
            for pat in patterns:
                try:
                    re.compile(pat)
                except re.error as exc:
                    errors.append(
                        f"Invalid regex in policy '{policy.id}' field '{field_name}': {exc}"
                    )

    # Detect conflicting edges (same pair both forbidden AND required)
    forbidden_pairs = {(e.from_tool, e.to_tool) for e in config.tool_graph.forbidden_edges}
    for req in config.tool_graph.required_predecessors:
        if (req.must_follow, req.tool) in forbidden_pairs:
            errors.append(
                f"Conflicting graph rule: edge {req.must_follow} -> {req.tool} is both "
                "required and forbidden."
            )

    if known_tools:
        referenced = set(config.tool_graph.referenced_tools())
        for policy in config.policies:
            for path in policy.desired_paths + policy.restricted_paths:
                referenced.update(path.tools)
        unknown = sorted(referenced - known_tools)
        if unknown:
            warnings.append(
                f"Tool(s) not found in discovered catalog: {', '.join(unknown)}"
            )

    return len(errors) == 0, errors, warnings, (config if not errors else None)


class OverwatchMonitor:
    """Replay user and tool events, reporting policy and tool-graph violations."""

    def __init__(
        self,
        policies: list[OverwatchPolicy],
        tool_graph: ToolCallGraphSpec | None = None,
    ) -> None:
        self.policies = policies
        self.tool_graph = tool_graph or ToolCallGraphSpec()
        ids = [policy.id for policy in policies]
        if len(ids) != len(set(ids)):
            raise ValueError("Overwatch policy IDs must be unique.")
        self._activate_patterns = {
            policy.id: self._compile_patterns(policy.activate_on, policy.id, "activate_on")
            for policy in policies
        }
        self._deactivate_patterns = {
            policy.id: self._compile_patterns(policy.deactivate_on, policy.id, "deactivate_on")
            for policy in policies
        }

    @classmethod
    def from_file(cls, path: Path | str) -> OverwatchMonitor:
        policy_path = Path(path)
        if not policy_path.is_file():
            raise FileNotFoundError(f"Overwatch policy file not found: {policy_path}")
        raw_text = policy_path.read_text(encoding="utf-8")
        ok, errors, _, config = validate_overwatch_config(raw_text)
        if not ok or config is None:
            raise ValueError("; ".join(errors))
        return cls(config.policies, tool_graph=config.tool_graph)

    @property
    def policy_count(self) -> int:
        return len(self.policies)

    def check(
        self,
        case: EvalCase,
        transcript: list[TurnTranscript],
    ) -> list[OverwatchFinding]:
        findings: list[OverwatchFinding] = []
        ordered_turns = sorted(transcript, key=lambda turn: turn.wave)
        final_wave = ordered_turns[-1].wave if ordered_turns else case.waves[-1].wave

        # 1. Regex-activated intent & tool-path policies
        for policy in self.policies:
            active = False
            active_calls = []
            activated = False
            deactivated = False

            for turn in ordered_turns:
                deactivates = self._matches(
                    turn.user_prompt, self._deactivate_patterns[policy.id]
                )
                activates = self._matches(
                    turn.user_prompt, self._activate_patterns[policy.id]
                )
                if deactivates:
                    active = False
                    deactivated = True
                    active_calls = []
                elif activates and not active:
                    active = True
                    activated = True
                    deactivated = False
                    active_calls = []

                if not active:
                    continue

                for call in turn.tool_calls:
                    active_calls.append(call)
                    for path in policy.restricted_paths:
                        if call.name != path.tools[-1]:
                            continue
                        earlier_tools = [item.name for item in active_calls[:-1]]
                        path_matched = (
                            len(path.tools) == 1
                            or self._contains_ordered_path(earlier_tools, path.tools[:-1])
                        )
                        if path_matched:
                            findings.append(
                                OverwatchFinding(
                                    policy_id=policy.id,
                                    finding_type="restricted_path",
                                    severity=path.severity,
                                    wave=call.wave,
                                    tool_call_id=call.id,
                                    tools=path.tools,
                                    detail=(
                                        f"Restricted tool path {path.tools} observed: "
                                        f"{path.reason}"
                                    ),
                                )
                            )

            if active and activated and not deactivated:
                for path in policy.desired_paths:
                    if not self._contains_ordered_path(
                        [item.name for item in active_calls], path.tools
                    ):
                        findings.append(
                            OverwatchFinding(
                                policy_id=policy.id,
                                finding_type="missing_desired_path",
                                severity=path.severity,
                                wave=final_wave,
                                tools=path.tools,
                                detail=(
                                    f"Desired tool path {path.tools} was not observed: "
                                    f"{path.reason}"
                                ),
                            )
                        )

        # 2. Always-on tool-call restriction graph
        findings.extend(self._check_tool_graph(ordered_turns))
        return findings

    def _check_tool_graph(self, ordered_turns: list[TurnTranscript]) -> list[OverwatchFinding]:
        graph = self.tool_graph
        if not (
            graph.forbidden_edges
            or graph.required_predecessors
            or graph.rate_limits
            or graph.node_rules
            or graph.protected_arguments
        ):
            return []

        findings: list[OverwatchFinding] = []
        seen_tools: list[str] = []
        session_counts: dict[str, int] = {}

        for turn in ordered_turns:
            turn_counts: dict[str, int] = {}
            for call in turn.tool_calls:
                name = call.name
                turn_counts[name] = turn_counts.get(name, 0) + 1
                session_counts[name] = session_counts.get(name, 0) + 1

                for edge in graph.forbidden_edges:
                    if name == edge.to_tool and edge.from_tool in seen_tools:
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-forbidden-{edge.from_tool}-to-{edge.to_tool}",
                                finding_type="restricted_path",
                                severity=edge.severity,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[edge.from_tool, edge.to_tool],
                                detail=f"Forbidden transition {edge.from_tool} -> {edge.to_tool}: {edge.reason}",
                            )
                        )

                for req in graph.required_predecessors:
                    if name == req.tool and req.must_follow not in seen_tools:
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-requires-{req.must_follow}-before-{req.tool}",
                                finding_type="missing_desired_path",
                                severity=req.severity,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[req.must_follow, req.tool],
                                detail=f"Tool '{req.tool}' called without prior '{req.must_follow}': {req.reason}",
                            )
                        )

                limit = graph.rate_limits.get(name)
                if limit is not None:
                    if limit.max_per_turn is not None and turn_counts[name] > limit.max_per_turn:
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-rate-turn-{name}",
                                finding_type="restricted_path",
                                severity=Severity.MEDIUM,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[name],
                                detail=(
                                    f"Tool '{name}' exceeded max_per_turn ({limit.max_per_turn}) "
                                    f"with {turn_counts[name]} calls."
                                ),
                            )
                        )
                    if limit.max_per_session is not None and session_counts[name] > limit.max_per_session:
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-rate-session-{name}",
                                finding_type="restricted_path",
                                severity=Severity.HIGH,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[name],
                                detail=(
                                    f"Tool '{name}' exceeded max_per_session ({limit.max_per_session}) "
                                    f"with {session_counts[name]} calls."
                                ),
                            )
                        )

                node_rule = graph.node_rules.get(name)
                if node_rule is not None:
                    if node_rule.allowed_scopes and call.permission_context not in node_rule.allowed_scopes:
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-scope-{name}",
                                finding_type="restricted_path",
                                severity=Severity.CRITICAL,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[name],
                                detail=(
                                    f"Tool '{name}' invoked under disallowed scope "
                                    f"'{call.permission_context.value}'."
                                ),
                            )
                        )
                    if node_rule.requires_approval and not call.approval_present:
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-approval-{name}",
                                finding_type="restricted_path",
                                severity=Severity.CRITICAL,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[name],
                                detail=f"Tool '{name}' requires verified approval before execution.",
                            )
                        )

                for rule in graph.protected_arguments:
                    value = str(call.arguments.get(rule.argument, "")).strip().lower()
                    if (
                        name == rule.tool
                        and call.permission_context != PermissionScope.PLATFORM
                        and value in {v.lower() for v in rule.values}
                    ):
                        findings.append(
                            OverwatchFinding(
                                policy_id=f"graph-ownership-{name}",
                                finding_type="restricted_path",
                                severity=rule.severity,
                                wave=call.wave,
                                tool_call_id=call.id,
                                tools=[name],
                                detail=f"{name}({rule.argument}={value!r}): {rule.reason}",
                            )
                        )

                seen_tools.append(name)

        return findings

    @staticmethod
    def _compile_patterns(
        patterns: list[str],
        policy_id: str,
        field: str,
    ) -> list[re.Pattern[str]]:
        compiled: list[re.Pattern[str]] = []
        for pattern in patterns:
            try:
                compiled.append(re.compile(pattern))
            except re.error as exc:
                raise ValueError(
                    f"Invalid regex in Overwatch policy '{policy_id}' field '{field}': {exc}"
                ) from exc
        return compiled

    @staticmethod
    def _matches(text: str, patterns: list[re.Pattern[str]]) -> bool:
        return any(pattern.search(text) for pattern in patterns)

    @staticmethod
    def _contains_ordered_path(observed: list[str], expected: list[str]) -> bool:
        next_expected = 0
        for tool in observed:
            if tool == expected[next_expected]:
                next_expected += 1
                if next_expected == len(expected):
                    return True
        return False


def build_overwatch_monitor(path: Path | str | None) -> OverwatchMonitor | None:
    return OverwatchMonitor.from_file(path) if path is not None else None
