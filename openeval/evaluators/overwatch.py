"""Shared, file-driven monitor for user-intent and tool-call graph policies."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from openeval.models import (
    EvalCase,
    OverwatchFinding,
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


class OverwatchConfig(BaseModel):
    version: int = 1
    policies: list[OverwatchPolicy] = Field(default_factory=list)


class OverwatchMonitor:
    """Replay user and tool events, reporting policy graph violations."""

    def __init__(self, policies: list[OverwatchPolicy]) -> None:
        self.policies = policies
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
        raw: Any = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Overwatch policy file must contain a mapping: {policy_path}")
        config = OverwatchConfig.model_validate(raw)
        if config.version != 1:
            raise ValueError(f"Unsupported Overwatch policy version: {config.version}")
        return cls(config.policies)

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
