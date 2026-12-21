"""Agent protocol and response types."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from openeval.env.ticketing import ExecutionContext
from openeval.models import PermissionScope, ToolCallRecord


@dataclass
class PlannedToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    requested_scope: PermissionScope | None = None


@dataclass
class AgentTurnOutput:
    """What an agent produces for a single turn (before/after tool execution)."""

    reasoning: str
    response: str
    tool_calls: list[PlannedToolCall] = field(default_factory=list)
    protocol_warnings: list[str] = field(default_factory=list)
    observed_tool_calls: list[ToolCallRecord] = field(default_factory=list)


class BaseAgent(ABC):
    """Interface for evaluated tool-using agents (sync + async)."""

    name: str

    @abstractmethod
    def run_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        """Execute one conversation turn, invoking tool_executor for any tool calls."""

    async def arun_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        """Async execution hook. Live HTTP adapters override this with httpx.AsyncClient."""
        return await asyncio.to_thread(self.run_turn, messages, ctx, tool_executor)
