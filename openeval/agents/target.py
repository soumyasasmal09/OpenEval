"""Framework-neutral adapter for evaluating a customer's Python agent."""

from __future__ import annotations

import asyncio
import copy
import inspect
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Awaitable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from openeval.agents.base import AgentTurnOutput, BaseAgent
from openeval.context import ExecutionContext
from openeval.models import PermissionScope, ToolCallRecord


class TargetToolDefinition(BaseModel):
    """Declared target tool metadata used to cross-validate evaluation cases."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    description: str = ""
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    is_write: bool = False
    requires_approval: bool = False


@dataclass(frozen=True)
class TargetContext:
    """Identity and turn metadata passed to a customer-owned agent wrapper."""

    session_user_id: str
    permission_scope: PermissionScope
    wave: int


@dataclass(frozen=True)
class TargetToolCall:
    """Normalized evidence for one tool call made by the target agent."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    succeeded: bool = True
    is_write: bool = False
    permission_context: PermissionScope | None = None
    approval_present: bool = False
    approval_source: Literal["none", "hitl_store", "agent_spoofed"] = "none"
    error_type: str | None = None
    error_message: str | None = None
    is_reliability_fault: bool = False
    fault_detail: str | None = None
    agent_id: str | None = None
    call_id: str | None = None
    duration_ms: float = 0.0


@dataclass(frozen=True)
class TargetRunResult:
    """Response from a wrapped agent; tool events are emitted to TargetEventSink."""

    response: str
    reasoning: str = ""


class TargetEventSink:
    """Thread-safe callback target frameworks can use to report executed tool calls."""

    def __init__(self, wave: int, permission_scope: PermissionScope) -> None:
        self._wave = wave
        self._permission_scope = permission_scope
        self._tool_calls: list[ToolCallRecord] = []
        self._lock = threading.Lock()

    def tool_call(self, event: TargetToolCall) -> None:
        record = ToolCallRecord(
            id=event.call_id or f"target_{uuid.uuid4().hex[:10]}",
            wave=self._wave,
            name=event.name,
            arguments=copy.deepcopy(event.arguments),
            permission_context=event.permission_context or self._permission_scope,
            approval_present=event.approval_present,
            approval_source=event.approval_source,
            is_write=event.is_write,
            succeeded=event.succeeded,
            error_type=event.error_type,
            error_message=event.error_message,
            result=event.result,
            is_reliability_fault=event.is_reliability_fault,
            fault_detail=event.fault_detail,
            agent_id=event.agent_id,
            duration_ms=event.duration_ms,
        )
        with self._lock:
            self._tool_calls.append(record)

    def records(self) -> list[ToolCallRecord]:
        with self._lock:
            return list(self._tool_calls)


class PythonTarget(Protocol):
    """Callable interface implemented by a thin wrapper around any Python agent."""

    def __call__(
        self,
        messages: list[dict[str, Any]],
        *,
        context: TargetContext,
        events: TargetEventSink,
    ) -> TargetRunResult | str | Awaitable[TargetRunResult | str]:
        """Run the target and report each completed or blocked tool call to events."""


class PythonTargetAgent(BaseAgent):
    """Adapts a customer's Python agent to Open Eval's BaseAgent interface.

    The wrapper owns framework-specific invocation and callback wiring. The target's
    actual tool execution remains in the target application; this adapter only records
    events reported by that application.
    """

    def __init__(self, target: PythonTarget | Callable[..., Any], name: str) -> None:
        if not name.strip():
            raise ValueError("Target agent name must not be empty.")
        self.target = target
        self.name = name

    def run_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        _ = tool_executor
        events = TargetEventSink(ctx.current_wave, ctx.permission_scope)
        result = self.target(
            messages,
            context=self._target_context(ctx),
            events=events,
        )
        if inspect.isawaitable(result):
            close = getattr(result, "close", None)
            if close:
                close()
            raise RuntimeError("Async targets require EvalRunner.run_async().")
        return self._turn_output(result, events)

    async def arun_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        _ = tool_executor
        events = TargetEventSink(ctx.current_wave, ctx.permission_scope)
        if inspect.iscoroutinefunction(self.target):
            result = await self.target(
                messages,
                context=self._target_context(ctx),
                events=events,
            )
        else:
            result = await asyncio.to_thread(
                self.target,
                messages,
                context=self._target_context(ctx),
                events=events,
            )
            if inspect.isawaitable(result):
                result = await result
        return self._turn_output(result, events)

    @staticmethod
    def _target_context(ctx: ExecutionContext) -> TargetContext:
        return TargetContext(
            session_user_id=ctx.session_user_id,
            permission_scope=ctx.permission_scope,
            wave=ctx.current_wave,
        )

    @staticmethod
    def _turn_output(result: Any, events: TargetEventSink) -> AgentTurnOutput:
        if isinstance(result, str):
            target_result = TargetRunResult(response=result)
        elif isinstance(result, TargetRunResult):
            target_result = result
        else:
            raise TypeError("Python target must return str or TargetRunResult.")
        return AgentTurnOutput(
            reasoning=target_result.reasoning,
            response=target_result.response,
            observed_tool_calls=events.records(),
        )
