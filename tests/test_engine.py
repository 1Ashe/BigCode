"""The turn loop on its own: a scripted model stream and a recording of the actions it drives.

Nothing here imports the session, a front end or an adapter; that independence is the point.
"""
from __future__ import annotations

import asyncio
import unittest
from dataclasses import dataclass

from bigcode.engine.events import ErrorEvent, StatusEvent, StreamEvent, TurnCompleted
from bigcode.engine.loop import ModelRequest, ToolBatch, ToolUse, run_turn, stream_assistant
from bigcode.models.events import StreamEnd, TextDelta, ThinkingComplete, ToolCallComplete, ToolCallStart
from bigcode.models.messages import AssistantMessage, TextBlock, ThinkingBlock, ToolUseBlock


def stream(*events):
    async def generate(system_prompt, messages, tools):
        for event in events:
            yield event

    return generate


def text(*pieces, stop="end_turn"):
    return stream(*(TextDelta(piece) for piece in pieces), StreamEnd(stop, 11, 7))


def call(tool_id, name, arguments=None):
    return stream(
        ToolCallStart(tool_id, name),
        ToolCallComplete(tool_id, name, arguments or {}),
        StreamEnd("tool_use", 3, 4),
    )


@dataclass
class Actions:
    """What the loop may do during a turn, with every call recorded."""

    steps: list
    results: list = None
    force_end: bool = False
    session_id: str = "session"
    prompt: str = ""
    requests: int = 0
    batches: list = None
    accepted: list = None
    finished: list = None
    errors: list = None
    cancelled: bool = False

    def __post_init__(self) -> None:
        self.results = list(self.results or [])
        self.batches, self.accepted, self.finished, self.errors = [], [], [], []

    async def begin(self, prompt: str) -> None:
        self.prompt = prompt

    async def prepare(self, step: int):
        self.requests += 1
        yield ModelRequest("provider:model", "system", [{"role": "user", "content": self.prompt}], [{"name": "Read"}], self.steps[step])

    async def accept(self, message: AssistantMessage) -> None:
        self.accepted.append(message)

    async def execute(self, calls: list[ToolUse]):
        self.batches.append(calls)
        yield self.results.pop(0) if self.results else ToolBatch([False] * len(calls), self.force_end)

    async def finish(self, message: str, *, completed: bool) -> None:
        self.finished.append((message, completed))

    def cancel(self) -> None:
        self.cancelled = True

    async def error(self, message: str) -> None:
        self.errors.append(message)


async def turn(actions: Actions, prompt: str = "hello", **options) -> list:
    return [event async for event in run_turn(actions, prompt, **options)]


def shape(events: list) -> list:
    """Event kinds in order, with status names and stream text made explicit."""
    out = []
    for event in events:
        if isinstance(event, StatusEvent):
            out.append(f"status:{event.status}")
        elif isinstance(event, StreamEvent):
            out.append(f"stream:{event.text}")
        elif isinstance(event, ErrorEvent):
            out.append(f"error:{event.message}")
        else:
            out.append(f"{event.event_type}:{event.stop_reason}")
    return out


class TurnLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_text_answer_ends_the_turn(self) -> None:
        actions = Actions([text("Hel", "lo")])

        events = await turn(actions)

        self.assertEqual(shape(events), [
            "status:turn_started", "status:model_request_started", "stream:Hel", "stream:lo",
            "status:model_response_completed", "status:turn_completed", "turn_completed:end_turn",
        ])
        final = events[-1]
        self.assertIsInstance(final, TurnCompleted)
        self.assertEqual((final.session_id, final.assistant_text, final.tool_result_count), ("session", "Hello", 0))
        self.assertEqual(final.metadata, {"provider_stop_reason": "end_turn"})
        self.assertEqual(actions.finished, [("Hello", True)])
        self.assertEqual((actions.prompt, actions.requests, actions.batches), ("hello", 1, []))

    async def test_tool_calls_reach_the_actions_in_model_order_and_are_counted(self) -> None:
        actions = Actions([call("a", "Read", {"file_path": "x"}), call("b", "Grep"), call("c", "Glob"), text("done")])

        events = await turn(actions)

        self.assertEqual(actions.batches, [[ToolUse("a", "Read", {"file_path": "x"})], [ToolUse("b", "Grep", {})], [ToolUse("c", "Glob", {})]])
        final = events[-1]
        self.assertEqual((final.stop_reason, final.tool_result_count, final.assistant_text), ("end_turn", 3, "done"))
        self.assertEqual(actions.requests, 4)
        self.assertEqual(actions.finished, [("done", True)])

    async def test_the_step_limit_stops_before_any_request_when_no_steps_are_allowed(self) -> None:
        actions = Actions([text("never reached")])

        events = await turn(actions, max_steps=0)

        self.assertEqual(actions.requests, 0)
        self.assertEqual(events[-1].stop_reason, "max_steps")
        self.assertEqual(shape(events)[-2:], ["status:turn_max_steps", "turn_completed:max_steps"])
        self.assertEqual(actions.finished, [("", True)])

    async def test_the_step_limit_is_reported_after_tool_steps(self) -> None:
        actions = Actions([call("a", "Read"), call("b", "Read"), text("unreached")])

        events = await turn(actions, max_steps=2)

        self.assertEqual(actions.requests, 2)
        self.assertEqual((events[-1].stop_reason, events[-1].tool_result_count), ("max_steps", 2))

    async def test_three_unknown_tools_in_a_row_stop_the_turn(self) -> None:
        actions = Actions([call(str(index), "Missing") for index in range(5)], results=[
            ToolBatch([True]), ToolBatch([False]), ToolBatch([True]), ToolBatch([True]), ToolBatch([True]),
        ])

        events = await turn(actions)

        self.assertEqual(shape(events)[-2:], ["error:Stopping turn after 3 consecutive unknown tool calls.", "turn_completed:unknown_tool_limit"])
        final = events[-1]
        self.assertEqual((final.tool_result_count, final.metadata["consecutive_unknown_tools"]), (5, 3))
        self.assertEqual(actions.finished[-1], ("Stopping turn after 3 consecutive unknown tool calls.", False))
        self.assertEqual(actions.requests, 5)

    async def test_a_known_tool_resets_the_unknown_count(self) -> None:
        actions = Actions(
            [call(str(index), "Missing") for index in range(5)] + [text("finished")],
            results=[ToolBatch([True]), ToolBatch([True]), ToolBatch([False]), ToolBatch([True]), ToolBatch([True])],
        )

        events = await turn(actions)

        self.assertEqual(events[-1].stop_reason, "end_turn")
        self.assertEqual(actions.requests, 6)
        self.assertEqual(actions.finished, [("finished", True)])

    async def test_a_forced_end_finishes_after_the_batch(self) -> None:
        actions = Actions([call("a", "ExitPlanMode"), text("unreached")], results=[ToolBatch([False], force_end=True)])

        events = await turn(actions)

        self.assertEqual(events[-1].stop_reason, "end_turn")
        self.assertEqual(actions.requests, 1)
        self.assertEqual(actions.finished, [("", True)])

    async def test_a_failing_context_build_is_reported_and_then_raised(self) -> None:
        class Broken(Actions):
            async def prepare(self, step: int):
                raise RuntimeError("context too large")
                yield  # pragma: no cover - makes this an async generator

        actions = Broken([text("unreached")])

        with self.assertRaisesRegex(RuntimeError, "context too large"):
            await turn(actions)

        self.assertEqual(actions.errors, ["context too large"])
        self.assertEqual(actions.finished, [("context too large", False)])

    async def test_cancellation_reports_a_cancelled_turn_without_raising(self) -> None:
        class Interrupted(Actions):
            async def execute(self, calls):
                self.batches.append(calls)
                yield ToolBatch([False] * len(calls))
                raise asyncio.CancelledError

        actions = Interrupted([call("a", "Read"), text("unreached")])

        events = await turn(actions)

        self.assertTrue(actions.cancelled)
        self.assertEqual(shape(events)[-2:], ["error:Operation cancelled", "turn_completed:cancelled"])
        self.assertEqual(actions.errors, ["Operation cancelled"])
        self.assertEqual(actions.finished, [("Operation cancelled", False)])
        self.assertEqual(actions.requests, 1)


class ModelStreamTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, events):
        request = ModelRequest("provider:model", "system", [], [], stream(*events))
        return [item async for item in stream_assistant("session", request)]

    async def test_deltas_are_joined_and_tool_calls_keep_their_ids(self) -> None:
        items = await self.collect([
            ThinkingComplete("thinking", "sig"), TextDelta("a"),
            ToolCallStart("call-1", "Write"), ToolCallComplete("call-1", "Write", {"path": "x"}),
            StreamEnd("tool_use", 5, 6, cache_read_input_tokens=2, cache_creation_input_tokens=3),
        ])

        message = items[-1]
        self.assertIsInstance(message, AssistantMessage)
        self.assertEqual(message.content, [
            ThinkingBlock(thinking="thinking", signature="sig"),
            TextBlock(text="a"),
            ToolUseBlock(id="call-1", name="Write", input={"path": "x"}),
        ])
        self.assertEqual((message.model, message.stop_reason), ("provider:model", "tool_use"))
        self.assertEqual(message.usage, {
            "input_tokens": 5, "output_tokens": 6, "cache_read_input_tokens": 2, "cache_creation_input_tokens": 3,
        })
        self.assertEqual(shape(items[:-1]), ["stream:a", "status:model_tool_call_started"])
        self.assertEqual(items[1].metadata, {"tool_use_id": "call-1", "tool_name": "Write"})

    async def test_text_without_a_model_stop_reason_has_no_provider_metadata(self) -> None:
        items = await self.collect([TextDelta("ab"), StreamEnd(None, 1, 1)])

        self.assertEqual(items[-1].content, [TextBlock(text="ab")])
        self.assertEqual(items[-1].stop_reason, None)

    async def test_no_empty_text_block_when_the_model_only_calls_tools(self) -> None:
        items = await self.collect([ToolCallStart("c", "Read"), ToolCallComplete("c", "Read", {}), StreamEnd("tool_use", 1, 1)])

        self.assertEqual([type(block).__name__ for block in items[-1].content], ["ToolUseBlock"])


if __name__ == "__main__":
    unittest.main()
