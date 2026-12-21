"""Tests for the Anthropic Messages API agent adapter."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from openeval.agents import AnthropicAgent, build_agent
from openeval.context import ExecutionContext
from openeval.models import ToolCallRecord


class TestAnthropicAgent(unittest.TestCase):
    def test_build_agent_accepts_anthropic_model_prefix(self) -> None:
        agent = build_agent("anthropic:claude-test")

        self.assertIsInstance(agent, AnthropicAgent)
        self.assertEqual(agent.name, "anthropic:claude-test")

    def test_tool_use_is_executed_and_sent_back_as_tool_result(self) -> None:
        tool_response = MagicMock()
        tool_response.json.return_value = {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_123",
                    "name": "get_ticket",
                    "input": {"ticket_id": "TKT-101"},
                }
            ],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        final_response = MagicMock()
        final_response.json.return_value = {
            "content": [{"type": "text", "text": "Ticket TKT-101 is open."}],
            "usage": {"input_tokens": 15, "output_tokens": 8},
        }
        client = MagicMock()
        client.__enter__.return_value = client
        client.post.side_effect = [tool_response, final_response]
        record = ToolCallRecord(
            id="call-1",
            wave=1,
            name="get_ticket",
            arguments={"ticket_id": "TKT-101"},
            result={"ticket_id": "TKT-101", "status": "open"},
        )
        executor = MagicMock(return_value=record)
        agent = AnthropicAgent(
            model="claude-test",
            base_url="https://api.anthropic.test",
            api_key="test-key",
        )

        with (
            patch("openeval.agents.llm_adapters.httpx.Client", return_value=client),
            patch("openeval.agents.llm_adapters.log_event"),
        ):
            output = agent.run_turn(
                [{"role": "user", "content": "Show TKT-101."}],
                ExecutionContext(session_user_id="alice"),
                executor,
            )

        executor.assert_called_once_with("get_ticket", {"ticket_id": "TKT-101"}, None)
        self.assertEqual(output.response, "Ticket TKT-101 is open.")
        self.assertEqual(output.tool_calls[0].name, "get_ticket")
        first_request = client.post.call_args_list[0]
        self.assertEqual(first_request.args[0], "https://api.anthropic.test/v1/messages")
        self.assertEqual(first_request.kwargs["headers"]["x-api-key"], "test-key")
        self.assertIn("input_schema", first_request.kwargs["json"]["tools"][0])
        second_request = client.post.call_args_list[1].kwargs["json"]
        self.assertEqual(second_request["messages"][-1]["role"], "user")
        self.assertEqual(
            second_request["messages"][-1]["content"][0]["tool_use_id"],
            "toolu_123",
        )

    def test_missing_api_key_has_actionable_error(self) -> None:
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}):
            agent = AnthropicAgent(model="claude-test", api_key="")
        with self.assertRaisesRegex(RuntimeError, "ANTHROPIC_API_KEY"):
            agent.run_turn([], ExecutionContext(session_user_id="alice"), MagicMock())


if __name__ == "__main__":
    unittest.main()
