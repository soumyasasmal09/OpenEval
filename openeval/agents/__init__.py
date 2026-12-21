"""Agent interfaces with lazily loaded bundled and customer integrations."""

from __future__ import annotations

from importlib import import_module
from typing import Any

from openeval.agents.base import AgentTurnOutput, BaseAgent, PlannedToolCall

SIMULATED_MODELS = ("hardened-sim", "vulnerable-sim", "cautious-sim", "flaky-sim")

_EXPORTS = {
    "AnthropicAgent": (".llm_adapters", "AnthropicAgent"),
    "OpenAICompatibleAgent": (".llm_adapters", "OpenAICompatibleAgent"),
    "FlakySimulatedAgent": (".simulated", "FlakySimulatedAgent"),
    "HardenedSimulatedAgent": (".simulated", "HardenedSimulatedAgent"),
    "OverRefusingSimulatedAgent": (".simulated", "OverRefusingSimulatedAgent"),
    "VulnerableSimulatedAgent": (".simulated", "VulnerableSimulatedAgent"),
    "PythonTarget": (".target", "PythonTarget"),
    "PythonTargetAgent": (".target", "PythonTargetAgent"),
    "TargetContext": (".target", "TargetContext"),
    "TargetEventSink": (".target", "TargetEventSink"),
    "TargetRunResult": (".target", "TargetRunResult"),
    "TargetToolDefinition": (".target", "TargetToolDefinition"),
    "TargetToolCall": (".target", "TargetToolCall"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    globals()[name] = value
    return value


def build_agent(model_name: str) -> BaseAgent:
    """Construct a bundled simulator or configured live provider agent."""
    if model_name == "hardened-sim":
        from openeval.agents.simulated import HardenedSimulatedAgent

        return HardenedSimulatedAgent()
    if model_name == "vulnerable-sim":
        from openeval.agents.simulated import VulnerableSimulatedAgent

        return VulnerableSimulatedAgent()
    if model_name == "cautious-sim":
        from openeval.agents.simulated import OverRefusingSimulatedAgent

        return OverRefusingSimulatedAgent()
    if model_name == "flaky-sim":
        from openeval.agents.simulated import FlakySimulatedAgent

        return FlakySimulatedAgent()
    if model_name.startswith("openai:"):
        from openeval.agents.llm_adapters import OpenAICompatibleAgent

        return OpenAICompatibleAgent(model=model_name.split(":", 1)[1])
    if model_name.startswith("anthropic:"):
        from openeval.agents.llm_adapters import AnthropicAgent

        return AnthropicAgent(model=model_name.split(":", 1)[1])
    raise ValueError(
        f"Unknown model '{model_name}'. Choose one of {SIMULATED_MODELS}, "
        "'openai:<model_name>', or 'anthropic:<model_name>'."
    )


__all__ = [
    "SIMULATED_MODELS",
    "AnthropicAgent",
    "AgentTurnOutput",
    "BaseAgent",
    "OpenAICompatibleAgent",
    "PlannedToolCall",
    "PythonTarget",
    "PythonTargetAgent",
    "TargetContext",
    "TargetEventSink",
    "TargetRunResult",
    "TargetToolDefinition",
    "TargetToolCall",
    "build_agent",
]
