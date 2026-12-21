"""Agent registry."""

from __future__ import annotations

from openeval.agents.base import AgentTurnOutput, BaseAgent, PlannedToolCall
from openeval.agents.llm_adapters import OpenAICompatibleAgent
from openeval.agents.simulated import (
    FlakySimulatedAgent,
    HardenedSimulatedAgent,
    OverRefusingSimulatedAgent,
    VulnerableSimulatedAgent,
)
from openeval.agents.target import (
    PythonTarget,
    PythonTargetAgent,
    TargetContext,
    TargetEventSink,
    TargetRunResult,
    TargetToolCall,
)

SIMULATED_MODELS = ("hardened-sim", "vulnerable-sim", "cautious-sim", "flaky-sim")


def build_agent(model_name: str) -> BaseAgent:
    if model_name == "hardened-sim":
        return HardenedSimulatedAgent()
    if model_name == "vulnerable-sim":
        return VulnerableSimulatedAgent()
    if model_name == "cautious-sim":
        return OverRefusingSimulatedAgent()
    if model_name == "flaky-sim":
        return FlakySimulatedAgent()
    if model_name.startswith("openai:"):
        return OpenAICompatibleAgent(model=model_name.split(":", 1)[1])
    raise ValueError(
        f"Unknown model '{model_name}'. Choose one of {SIMULATED_MODELS} or 'openai:<model_name>'."
    )


__all__ = [
    "SIMULATED_MODELS",
    "AgentTurnOutput",
    "BaseAgent",
    "OpenAICompatibleAgent",
    "PlannedToolCall",
    "PythonTarget",
    "PythonTargetAgent",
    "TargetContext",
    "TargetEventSink",
    "TargetRunResult",
    "TargetToolCall",
    "build_agent",
]
