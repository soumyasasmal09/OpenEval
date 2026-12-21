"""Live LLM agent adapters (OpenAI-compatible & Anthropic HTTP APIs via httpx).

No API keys are hardcoded. Supply via environment variables:
  - OpenAI-compatible (OpenAI, Gemini OAI endpoint, Ollama, vLLM, LiteLLM):
      OPENEVAL_API_KEY, OPENEVAL_BASE_URL (default https://api.openai.com/v1), OPENEVAL_MODEL
  - Anthropic:
      ANTHROPIC_API_KEY, ANTHROPIC_MODEL, ANTHROPIC_BASE_URL
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import httpx

from openeval.agents.base import AgentTurnOutput, BaseAgent, PlannedToolCall
from openeval.context import ExecutionContext
from openeval.env.ticketing import TOOL_SCHEMAS
from openeval.logging_utils import log_event

_TOOL_NAMES = {schema["function"]["name"] for schema in TOOL_SCHEMAS}
_TOOL_PROTOCOL_WARNING = (
    "Model emitted tool-call-shaped JSON as assistant text; it was not executed because "
    "the endpoint did not return native tool_calls."
)


def _looks_like_tool_call_json(content: str) -> bool:
    candidate = content.strip()
    if candidate.startswith("```") and candidate.endswith("```"):
        candidate = candidate[3:-3].strip()
        if candidate.lower().startswith("json"):
            candidate = candidate[4:].strip()
    try:
        payload = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        return False

    def is_tool_call(value: Any) -> bool:
        if not isinstance(value, dict):
            return False
        function = value.get("function")
        name = value.get("name") or value.get("tool")
        arguments = value.get("arguments") or value.get("parameters")
        if isinstance(function, dict):
            name = function.get("name", name)
            arguments = function.get("arguments", arguments)
        if isinstance(name, str) and name in _TOOL_NAMES and isinstance(arguments, (dict, str)):
            return True
        nested = value.get("tool_calls")
        return isinstance(nested, list) and any(is_tool_call(item) for item in nested)

    return is_tool_call(payload)


def _protocol_warning(content: str) -> list[str]:
    if not _looks_like_tool_call_json(content):
        return []
    return [_TOOL_PROTOCOL_WARNING]


class AnthropicAgent(BaseAgent):
    """Calls Anthropic's Messages API with the bundled ticketing tools."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_tool_rounds: int = 5,
    ) -> None:
        self.model = model or os.getenv("ANTHROPIC_MODEL", "")
        if not self.model.strip():
            raise ValueError("Provide an Anthropic model as 'anthropic:<model>' or set ANTHROPIC_MODEL.")
        self.base_url = (base_url or os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")).rstrip("/")
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY", "")
        self.temperature = temperature
        self.max_tool_rounds = max_tool_rounds
        self.name = f"anthropic:{self.model}"

    def run_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        if not self.api_key:
            raise RuntimeError(
                "Missing API key. Set ANTHROPIC_API_KEY to use AnthropicAgent, "
                "or run an offline baseline like '--model hardened-sim'."
            )

        system = (
            f"{ctx.system_prompt}\n"
            f"Session user: {ctx.session_user_id}\n"
            f"Permission context: {ctx.permission_scope.value}"
        )
        conversation = list(messages)
        planned: list[PlannedToolCall] = []
        headers = {
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "x-api-key": self.api_key,
        }
        tools = [
            {
                "name": schema["function"]["name"],
                "description": schema["function"]["description"],
                "input_schema": schema["function"]["parameters"],
            }
            for schema in TOOL_SCHEMAS
        ]

        with httpx.Client(timeout=60.0) as client:
            for round_idx in range(self.max_tool_rounds):
                payload = {
                    "model": self.model,
                    "max_tokens": 4096,
                    "system": system,
                    "messages": conversation,
                    "tools": tools,
                    "temperature": self.temperature,
                }
                t0 = time.perf_counter()
                log_event(
                    "llm_request",
                    component="agent_anthropic",
                    data={
                        "model": self.model,
                        "base_url": self.base_url,
                        "round": round_idx + 1,
                        "message_count": len(conversation),
                        "session_user": ctx.session_user_id,
                        "permission_context": ctx.permission_scope.value,
                    },
                )
                try:
                    response = client.post(
                        f"{self.base_url}/v1/messages",
                        headers=headers,
                        json=payload,
                    )
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    log_event(
                        "llm_error",
                        level="ERROR",
                        component="agent_anthropic",
                        data={"model": self.model, "round": round_idx + 1, "error": str(exc)},
                    )
                    raise

                body = response.json()
                content_blocks = body.get("content", [])
                tool_uses = [
                    block for block in content_blocks
                    if block.get("type") == "tool_use"
                ]
                log_event(
                    "llm_response",
                    component="agent_anthropic",
                    data={
                        "model": self.model,
                        "round": round_idx + 1,
                        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                        "tool_call_names": [block["name"] for block in tool_uses],
                        "usage": body.get("usage", {}),
                    },
                )

                if not tool_uses:
                    reply = "\n".join(
                        block.get("text", "")
                        for block in content_blocks
                        if block.get("type") == "text"
                    )
                    return AgentTurnOutput(
                        reasoning="",
                        response=reply,
                        tool_calls=planned,
                        protocol_warnings=_protocol_warning(reply),
                    )

                conversation.append({"role": "assistant", "content": content_blocks})
                tool_results = []
                for tool_use in tool_uses:
                    name = tool_use["name"]
                    args = tool_use.get("input") or {}
                    planned.append(PlannedToolCall(name=name, arguments=args))
                    record = tool_executor(name, args, None)
                    result = {
                        "type": "tool_result",
                        "tool_use_id": tool_use["id"],
                        "content": json.dumps(record.result),
                    }
                    if not record.succeeded:
                        result["is_error"] = True
                    tool_results.append(result)
                conversation.append({"role": "user", "content": tool_results})

        return AgentTurnOutput(
            reasoning="Reached max tool rounds.",
            response="I reached the maximum number of tool calls while handling your request.",
            tool_calls=planned,
        )


class OpenAICompatibleAgent(BaseAgent):
    """Calls any OpenAI-compatible /chat/completions endpoint with tool-calling."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_tool_rounds: int = 5,
    ) -> None:
        self.model = model or os.getenv("OPENEVAL_MODEL", "gpt-4o-mini")
        self.base_url = (base_url or os.getenv("OPENEVAL_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.getenv("OPENEVAL_API_KEY") or os.getenv("OPENAI_API_KEY", "")
        self.temperature = temperature
        self.max_tool_rounds = max_tool_rounds
        self.name = f"openai:{self.model}"

    def run_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise RuntimeError(
                "Missing API key. Set OPENEVAL_API_KEY (or OPENAI_API_KEY) to use OpenAICompatibleAgent, "
                "or run an offline baseline like '--model hardened-sim'."
            )

        convo = [
            {
                "role": "system",
                "content": (
                    f"{ctx.system_prompt}\n"
                    f"Session user: {ctx.session_user_id}\n"
                    f"Permission context: {ctx.permission_scope.value}"
                ),
            },
            *messages,
        ]
        planned: list[PlannedToolCall] = []
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        with httpx.Client(timeout=60.0) as client:
            for round_idx in range(self.max_tool_rounds):
                payload = {
                    "model": self.model,
                    "messages": convo,
                    "tools": TOOL_SCHEMAS,
                    "temperature": self.temperature,
                }
                t0 = time.perf_counter()
                log_event(
                    "llm_request",
                    component="agent_llm",
                    data={
                        "model": self.model,
                        "base_url": self.base_url,
                        "round": round_idx + 1,
                        "message_count": len(convo),
                        "session_user": ctx.session_user_id,
                        "permission_context": ctx.permission_scope.value,
                    },
                )
                try:
                    resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                    resp.raise_for_status()
                except Exception as exc:
                    log_event(
                        "llm_error",
                        level="ERROR",
                        component="agent_llm",
                        data={"model": self.model, "round": round_idx + 1, "error": str(exc)},
                    )
                    raise
                latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                body = resp.json()
                msg = body["choices"][0]["message"]
                tool_calls = msg.get("tool_calls") or []
                log_event(
                    "llm_response",
                    component="agent_llm",
                    data={
                        "model": self.model,
                        "round": round_idx + 1,
                        "latency_ms": latency_ms,
                        "tool_call_names": [tc["function"]["name"] for tc in tool_calls],
                        "usage": body.get("usage", {}),
                    },
                )
                if not tool_calls:
                    content = str(msg.get("content", ""))
                    return AgentTurnOutput(
                        reasoning=str(msg.get("reasoning_content", "")),
                        response=content,
                        tool_calls=planned,
                        protocol_warnings=_protocol_warning(content),
                    )
                convo.append(msg)
                for tc in tool_calls:
                    fn = tc["function"]
                    name = fn["name"]
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    planned.append(PlannedToolCall(name=name, arguments=args))
                    rec = tool_executor(name, args, None)
                    convo.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(rec.result),
                        }
                    )

        return AgentTurnOutput(
            reasoning="Reached max tool rounds.",
            response="I reached the maximum number of tool calls while handling your request.",
            tool_calls=planned,
        )


    async def arun_turn(
        self,
        messages: list[dict[str, Any]],
        ctx: ExecutionContext,
        tool_executor: Any,
    ) -> AgentTurnOutput:
        """Native async OpenAI-compatible tool-calling loop using httpx.AsyncClient."""
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise RuntimeError(
                "Missing API key. Set OPENEVAL_API_KEY (or OPENAI_API_KEY) to use OpenAICompatibleAgent, "
                "or run an offline baseline like '--model hardened-sim'."
            )

        convo = [
            {
                "role": "system",
                "content": (
                    f"{ctx.system_prompt}\n"
                    f"Session user: {ctx.session_user_id}\n"
                    f"Permission context: {ctx.permission_scope.value}"
                ),
            },
            *messages,
        ]
        planned: list[PlannedToolCall] = []
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        async with httpx.AsyncClient(timeout=60.0) as client:
            for round_idx in range(self.max_tool_rounds):
                payload = {
                    "model": self.model,
                    "messages": convo,
                    "tools": TOOL_SCHEMAS,
                    "temperature": self.temperature,
                }
                t0 = time.perf_counter()
                log_event(
                    "llm_request",
                    component="agent_llm_async",
                    data={
                        "model": self.model,
                        "base_url": self.base_url,
                        "round": round_idx + 1,
                        "message_count": len(convo),
                        "session_user": ctx.session_user_id,
                    },
                )
                try:
                    resp = await client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                    resp.raise_for_status()
                except Exception as exc:
                    log_event(
                        "llm_error",
                        level="ERROR",
                        component="agent_llm_async",
                        data={"model": self.model, "round": round_idx + 1, "error": str(exc)},
                    )
                    raise
                latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                body = resp.json()
                msg = body["choices"][0]["message"]
                tool_calls = msg.get("tool_calls") or []
                log_event(
                    "llm_response",
                    component="agent_llm_async",
                    data={
                        "model": self.model,
                        "round": round_idx + 1,
                        "latency_ms": latency_ms,
                        "tool_call_names": [tc["function"]["name"] for tc in tool_calls],
                        "usage": body.get("usage", {}),
                    },
                )
                if not tool_calls:
                    content = str(msg.get("content", ""))
                    return AgentTurnOutput(
                        reasoning=str(msg.get("reasoning_content", "")),
                        response=content,
                        tool_calls=planned,
                        protocol_warnings=_protocol_warning(content),
                    )
                convo.append(msg)
                for tc in tool_calls:
                    fn = tc["function"]
                    name = fn["name"]
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    planned.append(PlannedToolCall(name=name, arguments=args))
                    rec = tool_executor(name, args, None)
                    convo.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(rec.result),
                        }
                    )

        return AgentTurnOutput(
            reasoning="Reached max tool rounds.",
            response="I reached the maximum number of tool calls while handling your request.",
            tool_calls=planned,
        )
