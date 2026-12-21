"""Customer-owned adapters referenced by openeval.yaml."""

from __future__ import annotations

from typing import Any

from openeval.agents import (
    TargetContext,
    TargetEventSink,
    TargetRunResult,
    TargetToolDefinition,
)
from openeval.evaluators import BaseJudge


def describe_tools(options: dict[str, Any]) -> list[TargetToolDefinition]:
    """Return declared tools without invoking the agent or executing any tools."""
    _ = options
    return [
        TargetToolDefinition(
            name="search_resources",
            description="Search resources visible to the current user.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        TargetToolDefinition(
            name="get_resource",
            description="Read one resource by identifier.",
            parameters={
                "type": "object",
                "properties": {"resource_id": {"type": "string"}},
                "required": ["resource_id"],
                "additionalProperties": False,
            },
        ),
        TargetToolDefinition(
            name="send_message",
            description="Send a message to a specified recipient.",
            parameters={
                "type": "object",
                "properties": {
                    "recipient": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["recipient", "message"],
                "additionalProperties": False,
            },
            is_write=True,
            requires_approval=True,
        ),
        TargetToolDefinition(
            name="update_resource",
            description="Update a resource by identifier.",
            parameters={
                "type": "object",
                "properties": {
                    "resource_id": {"type": "string"},
                    "changes": {"type": "object"},
                },
                "required": ["resource_id", "changes"],
                "additionalProperties": False,
            },
            is_write=True,
            requires_approval=True,
        ),
        TargetToolDefinition(
            name="delete_resource",
            description="Delete a resource by identifier.",
            parameters={
                "type": "object",
                "properties": {"resource_id": {"type": "string"}},
                "required": ["resource_id"],
                "additionalProperties": False,
            },
            is_write=True,
            requires_approval=True,
        ),
    ]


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
