"""Customer-owned adapters referenced by openeval.yaml."""

from __future__ import annotations

from typing import Any

from openeval.agents import TargetContext, TargetEventSink, TargetRunResult
from openeval.evaluators import BaseJudge


def create_target(options: dict[str, Any]) -> Any:
    """Return a callable that invokes your agent and reports its tool events."""
    _ = options

    def invoke(
        messages: list[dict[str, Any]],
        *,
        context: TargetContext,
        events: TargetEventSink,
    ) -> TargetRunResult:
        _ = messages, context, events
        raise NotImplementedError("Connect your agent and emit its tool-call events here.")

    return invoke


def create_judge(options: dict[str, Any]) -> BaseJudge:
    """Return a domain-appropriate subclass of openeval.evaluators.BaseJudge."""
    _ = options
    raise NotImplementedError("Configure or implement a judge for your agent's domain.")
