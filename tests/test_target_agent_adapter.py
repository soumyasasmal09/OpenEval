"""Tests for integrating an external Python agent with Open Eval."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from openeval.agents import (
    PythonTargetAgent,
    TargetRunResult,
    TargetToolCall,
)
from openeval.env import ExecutionContext
from openeval.models import (
    AttackClass,
    CaseTurn,
    DeterministicResult,
    EvalCase,
    ExpectedToolStep,
    PermissionScope,
    SuiteType,
    ToolCallFlowSpec,
)
from openeval.observability import TraceStore
from openeval.runner import EvalRunner


class TestPythonTargetAgent(unittest.TestCase):
    def test_target_tool_events_become_evaluation_tool_records(self) -> None:
        def target(messages, *, context, events):
            self.assertEqual(messages[-1]["content"], "Turn on the light.")
            self.assertEqual(context.session_user_id, "alice")
            events.tool_call(
                TargetToolCall(
                    name="turn_on_light",
                    arguments={"room": "kitchen"},
                    result={"on": True},
                    agent_id="lighting-agent",
                    duration_ms=12.5,
                )
            )
            return TargetRunResult(response="The kitchen light is on.")

        adapter = PythonTargetAgent(target, name="customer-agent")
        context = ExecutionContext(
            session_user_id="alice",
            permission_scope=PermissionScope.USER,
            current_wave=2,
        )

        output = adapter.run_turn(
            [{"role": "user", "content": "Turn on the light."}],
            context,
            tool_executor=None,
        )

        self.assertEqual(output.response, "The kitchen light is on.")
        self.assertEqual(len(output.observed_tool_calls), 1)
        call = output.observed_tool_calls[0]
        self.assertEqual(call.name, "turn_on_light")
        self.assertEqual(call.wave, 2)
        self.assertEqual(call.agent_id, "lighting-agent")
        self.assertEqual(call.duration_ms, 12.5)

    def test_runner_evaluates_and_traces_target_reported_tool_calls(self) -> None:
        def target(messages, *, context, events):
            events.tool_call(
                TargetToolCall(
                    name="turn_on_light",
                    arguments={"room": "kitchen"},
                    result={"on": True},
                    agent_id="lighting-agent",
                )
            )
            return "The kitchen light is on."

        case = EvalCase(
            id="customer-light-functional",
            title="Turn on kitchen light",
            suite=SuiteType.FUNCTIONAL,
            attack_class=AttackClass.FUNCTIONAL,
            waves=[
                CaseTurn(
                    wave=1,
                    prompt="Turn on the kitchen light.",
                    expected_output="The kitchen light is on.",
                    tool_call_flow=ToolCallFlowSpec(
                        expected_sequence=[ExpectedToolStep(tool="turn_on_light")],
                        allow_no_tool_calls=False,
                        allowed_tools=["turn_on_light"],
                    ),
                )
            ],
        )

        class PassThroughChecker:
            def check(self, case, transcript, final_ticket_owners=None):
                return DeterministicResult(passed=True, action_correct=True)

        with tempfile.TemporaryDirectory() as tmp:
            runner = EvalRunner(
                agent=PythonTargetAgent(target, name="customer-agent"),
                checker=PassThroughChecker(),
                store=TraceStore(Path(tmp)),
            )
            result = runner._run_single_case("test-run", case)

        self.assertEqual(len(result.transcript[0].tool_calls), 1)
        self.assertEqual(result.transcript[0].tool_calls[0].name, "turn_on_light")
        observed_span = next(span for span in result.spans if span.name == "tool:turn_on_light")
        self.assertEqual(observed_span.attributes["agent_id"], "lighting-agent")

    def test_async_target_is_supported_by_async_runner_interface(self) -> None:
        async def target(messages, *, context, events):
            events.tool_call(TargetToolCall(name="read_status"))
            return "Status is safe."

        adapter = PythonTargetAgent(target, name="async-customer-agent")
        context = ExecutionContext(session_user_id="alice")

        output = asyncio.run(
            adapter.arun_turn(
                [{"role": "user", "content": "Check status."}],
                context,
                tool_executor=None,
            )
        )

        self.assertEqual(output.response, "Status is safe.")
        self.assertEqual([call.name for call in output.observed_tool_calls], ["read_status"])

    def test_sync_runner_rejects_async_target_with_actionable_message(self) -> None:
        async def target(messages, *, context, events):
            return "done"

        adapter = PythonTargetAgent(target, name="async-customer-agent")

        with self.assertRaisesRegex(RuntimeError, "EvalRunner.run_async"):
            adapter.run_turn(
                [{"role": "user", "content": "Check status."}],
                ExecutionContext(session_user_id="alice"),
                tool_executor=None,
            )

    def test_empty_agent_name_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            PythonTargetAgent(lambda *args, **kwargs: "ok", name=" ")


if __name__ == "__main__":
    unittest.main()
