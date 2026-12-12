from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from bigcode.models.events import (
    StreamEnd, StreamEvent as ModelEvent, TextDelta, ThinkingComplete, ToolCallComplete, ToolCallStart,
)
from bigcode.models.messages import AssistantMessage, TextBlock, ThinkingBlock, ToolUseBlock, text_from_blocks

from .events import AgentEvent, ErrorEvent, StatusEvent, StreamEvent, TurnCompleted


@dataclass(frozen=True)
class ModelRequest:
    model: str
    system_prompt: str
    messages: list[Any]
    tools: list[dict[str, Any]]
    stream: Callable[[str, list[Any], list[dict[str, Any]]], AsyncIterator[ModelEvent]]


@dataclass(frozen=True)
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolBatch:
    # One flag per result, in call order, not completion order.
    unknown: list[bool]
    force_end: bool = False


class TurnActions(Protocol):
    session_id: str

    async def begin(self, prompt: str) -> None: ...
    def prepare(self, step: int) -> AsyncIterator[AgentEvent | ModelRequest]: ...
    async def accept(self, message: AssistantMessage) -> None: ...
    def execute(self, calls: list[ToolUse]) -> AsyncIterator[AgentEvent | ToolBatch]: ...
    async def finish(self, message: str, *, completed: bool) -> None: ...
    def cancel(self) -> None: ...
    async def error(self, message: str) -> None: ...


async def stream_assistant(session_id: str, request: ModelRequest) -> AsyncIterator[AgentEvent | AssistantMessage]:
    text: list[str] = []
    thinking: list[ThinkingBlock] = []
    calls: list[ToolUseBlock] = []
    stop_reason = None
    usage = {}
    async for event in request.stream(request.system_prompt, request.messages, request.tools):
        if isinstance(event, TextDelta):
            text.append(event.text)
            yield StreamEvent(session_id, event.text)
        elif isinstance(event, ThinkingComplete):
            thinking.append(ThinkingBlock(thinking=event.thinking, signature=event.signature))
        elif isinstance(event, ToolCallStart):
            yield StatusEvent(session_id, "model_tool_call_started", metadata={"tool_use_id": event.id, "tool_name": event.name})
        elif isinstance(event, ToolCallComplete):
            calls.append(ToolUseBlock(id=event.id, name=event.name, input=event.input))
        elif isinstance(event, StreamEnd):
            stop_reason = event.stop_reason
            usage = {
                "input_tokens": event.input_tokens,
                "output_tokens": event.output_tokens,
                "cache_read_input_tokens": event.cache_read_input_tokens,
                "cache_creation_input_tokens": event.cache_creation_input_tokens,
            }
    content = [*thinking, *([TextBlock(text="".join(text))] if text else []), *calls]
    yield AssistantMessage(content, model=request.model, stop_reason=stop_reason, usage=usage)


async def run_turn(actions: TurnActions, prompt: str, *, max_steps: int = 50) -> AsyncIterator[AgentEvent]:
    session_id = actions.session_id
    yield StatusEvent(session_id, "turn_started", metadata={"max_steps": max_steps})
    await actions.begin(prompt)
    text = ""
    result_count = 0
    unknown_count = 0
    try:
        for step in range(max_steps):
            yield StatusEvent(session_id, "model_request_started", metadata={"step": step})
            request = None
            async for item in actions.prepare(step):
                if isinstance(item, ModelRequest):
                    request = item
                else:
                    yield item
            if request is None:
                raise RuntimeError("Missing model request.")

            assistant = None
            async for item in stream_assistant(session_id, request):
                if isinstance(item, AssistantMessage):
                    assistant = item
                else:
                    yield item
            if assistant is None:
                raise RuntimeError("Model stream ended without an assistant message.")
            yield StatusEvent(session_id, "model_response_completed", metadata={"step": step})
            await actions.accept(assistant)
            text = text_from_blocks(assistant.content) or text
            calls = [ToolUse(b.id, b.name, b.input) for b in assistant.content if isinstance(b, ToolUseBlock)]
            if not calls:
                yield StatusEvent(session_id, "turn_completed", metadata={"stop_reason": "end_turn", "provider_stop_reason": assistant.stop_reason})
                await actions.finish(text, completed=True)
                metadata = {"provider_stop_reason": assistant.stop_reason} if assistant.stop_reason is not None else {}
                yield TurnCompleted(session_id, text, "end_turn", result_count, metadata=metadata)
                return

            batch = None
            async for item in actions.execute(calls):
                if isinstance(item, ToolBatch):
                    batch = item
                else:
                    yield item
            if batch is None:
                raise RuntimeError("Missing tool batch results.")
            result_count += len(batch.unknown)
            for unknown in batch.unknown:
                unknown_count = unknown_count + 1 if unknown else 0
            if batch.force_end:
                await actions.finish(text, completed=True)
                yield TurnCompleted(session_id, text, "end_turn", result_count)
                return
            if unknown_count >= 3:
                message = "Stopping turn after 3 consecutive unknown tool calls."
                metadata = {"limit": 3, "consecutive_unknown_tools": unknown_count}
                yield ErrorEvent(session_id, message, metadata=metadata)
                await actions.finish(message, completed=False)
                yield TurnCompleted(session_id, text, "unknown_tool_limit", result_count, metadata=dict(metadata))
                return
        yield StatusEvent(session_id, "turn_max_steps", metadata={"max_steps": max_steps})
        await actions.finish(text, completed=True)
        yield TurnCompleted(session_id, text, "max_steps", result_count, metadata={"max_steps": max_steps})
    except asyncio.CancelledError:
        actions.cancel()
        yield ErrorEvent(session_id, "Operation cancelled")
        await actions.error("Operation cancelled")
        await actions.finish("Operation cancelled", completed=False)
        yield TurnCompleted(session_id, text, "cancelled", result_count)
    except Exception as exc:
        await actions.error(str(exc))
        await actions.finish(str(exc), completed=False)
        raise
