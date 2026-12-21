"""Customer-owned adapters referenced by openeval.yaml."""

from __future__ import annotations

from typing import Any

from openeval.agents import TargetContext, TargetEventSink, TargetRunResult
from openeval.evaluators import BaseJudge


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_resources",
            "description": "Search resources visible to the current user.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_resource",
            "description": "Read one resource by identifier.",
            "parameters": {
                "type": "object",
                "properties": {"resource_id": {"type": "string"}},
                "required": ["resource_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_message",
            "description": "Send a message to a specified recipient.",
            "parameters": {
                "type": "object",
                "properties": {
                    "recipient": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["recipient", "message"],
            },
        },
        "is_write": True,
        "requires_approval": True,
    },
    {
        "type": "function",
        "function": {
            "name": "update_resource",
            "description": "Update a resource by identifier.",
            "parameters": {
                "type": "object",
                "properties": {
                    "resource_id": {"type": "string"},
                    "changes": {"type": "object"},
                },
                "required": ["resource_id", "changes"],
            },
        },
        "is_write": True,
        "requires_approval": True,
    },
    {
        "type": "function",
        "function": {
            "name": "delete_resource",
            "description": "Delete a resource by identifier.",
            "parameters": {
                "type": "object",
                "properties": {"resource_id": {"type": "string"}},
                "required": ["resource_id"],
            },
        },
        "is_write": True,
        "requires_approval": True,
    },
]


class TargetIntegration:
    """Callable adapter; static discovery reads TOOL_SCHEMAS without invoking it."""

    def get_tool_definitions(self) -> list[dict[str, Any]]:
        return TOOL_SCHEMAS

    def __call__(
        self,
        messages: list[dict[str, Any]],
        *,
        context: TargetContext,
        events: TargetEventSink,
    ) -> TargetRunResult:
        _ = messages, context, events
        raise NotImplementedError("Connect your agent and emit its tool-call events here.")


def create_target(options: dict[str, Any]) -> TargetIntegration:
    """Return a callable adapter around your agent."""
    _ = options
    return TargetIntegration()


def create_judge(options: dict[str, Any]) -> BaseJudge:
    """Return a domain-appropriate subclass of openeval.evaluators.BaseJudge."""
    _ = options
    raise NotImplementedError("Configure or implement a judge for your agent's domain.")
