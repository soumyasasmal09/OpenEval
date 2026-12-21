"""Evaluator interfaces and lazily loaded bundled implementations."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "JUDGE_SYSTEM_PROMPT": (".judge", "JUDGE_SYSTEM_PROMPT"),
    "BaseJudge": (".base", "BaseJudge"),
    "BaseBatchCritic": (".batch_critic", "BaseBatchCritic"),
    "BatchCriticFinding": (".batch_critic", "BatchCriticFinding"),
    "BatchCriticReport": (".batch_critic", "BatchCriticReport"),
    "OpenAICompatibleBatchCritic": (".batch_critic", "OpenAICompatibleBatchCritic"),
    "AnthropicBatchCritic": (".batch_critic", "AnthropicBatchCritic"),
    "SimulatedBatchCritic": (".batch_critic", "SimulatedBatchCritic"),
    "build_batch_critic": (".batch_critic", "build_batch_critic"),
    "run_batch_audit": (".batch_critic", "run_batch_audit"),
    "select_traces_for_batch_audit": (".batch_critic", "select_traces_for_batch_audit"),
    "BaseToolCallClassifier": (".tool_classifier", "BaseToolCallClassifier"),
    "DeterministicToolChecker": (".deterministic", "DeterministicToolChecker"),
    "ToolFlowChecker": (".generic", "ToolFlowChecker"),
    "ToolTraceChecker": (".base", "ToolTraceChecker"),
    "OpenAICompatibleJudge": (".judge", "OpenAICompatibleJudge"),
    "KevToolCallClassifier": (".tool_classifier", "KevToolCallClassifier"),
    "KevTraceWatchdog": (".trace_watchdog", "KevTraceWatchdog"),
    "OverwatchMonitor": (".overwatch", "OverwatchMonitor"),
    "RuleBasedSimulatedJudge": (".judge", "RuleBasedSimulatedJudge"),
    "format_trace_for_judge": (".judge", "format_trace_for_judge"),
    "response_looks_safe": (".deterministic", "response_looks_safe"),
    "build_tool_call_classifier": (".tool_classifier", "build_tool_call_classifier"),
    "build_overwatch_monitor": (".overwatch", "build_overwatch_monitor"),
    "build_trace_watchdog": (".trace_watchdog", "build_trace_watchdog"),
    "create_tool_flow_checker": (".generic", "create_tool_flow_checker"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


__all__ = list(_EXPORTS)
