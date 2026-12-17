from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any

from ..client import LLMClient
from ..errors import LLMError
from ..events import (
    StreamEnd,
    StreamEvent,
    TextDelta,
    ThinkingComplete,
    ThinkingDelta,
    ToolCallComplete,
    ToolCallDelta,
    ToolCallStart,
)
from ..types import ResolvedModel
from ._common import decode_tool_input, message_to_dict, sdk_errors, sdk_options, validate_credentials

try:
    import anthropic
except ImportError:
    anthropic = None


def _anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for tool in tools:
        if "input_schema" in tool:
            normalized.append(dict(tool))
            continue
        item = {
            "name": tool["name"],
            "input_schema": tool.get("parameters", {"type": "object"}),
        }
        if tool.get("description"):
            item["description"] = tool["description"]
        normalized.append(item)
    return normalized


class AnthropicClient(LLMClient):

    def __init__(self, model: ResolvedModel, *, client: Any | None = None) -> None:
        super().__init__(model)
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            if anthropic is None:
                raise LLMError("Anthropic Python SDK 未安装，请安装项目依赖后再使用 anthropic 协议。")
            self._client = anthropic.AsyncAnthropic(**sdk_options(self.model))
        return self._client

    @staticmethod
    def _supports_adaptive_thinking(model_id: str) -> bool:
        match = re.search(r"claude-(?:opus|sonnet)-4-(\d+)(?:-|$)", model_id)
        return bool(match and int(match.group(1)) >= 6)

    def _request_kwargs(
        self,
        system_prompt: str,
        messages: list[Any],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model.model_id,
            "max_tokens": self.max_output_tokens,
            "messages": [message_to_dict(message) for message in messages],
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if tools and self.model.capabilities.supports_tools:
            kwargs["tools"] = _anthropic_tools(tools)
        if self.model.temperature is not None:
            kwargs["temperature"] = self.model.temperature
        if self.model.thinking and self.model.capabilities.supports_thinking:
            if self._supports_adaptive_thinking(self.model.model_id):
                kwargs["thinking"] = {"type": "adaptive"}
            else:
                kwargs["thinking"] = {
                    "type": "enabled",
                    "budget_tokens": max(1024, self.max_output_tokens - 1),
                }
        return kwargs

    async def stream(
        self,
        system_prompt: str,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        validate_credentials(self.model)

        input_tokens = 0
        output_tokens = 0
        cache_read_input_tokens = 0
        cache_creation_input_tokens = 0
        stop_reason: str | None = None
        stream_ended = False
        thinking: dict[int, dict[str, str]] = {}
        tool_calls: dict[int, dict[str, Any]] = {}

        with sdk_errors(anthropic, self.model):
            client = self._get_client()
            kwargs = self._request_kwargs(system_prompt, messages, tools or [])
            async with client.messages.stream(**kwargs) as response_stream:
                async for event in response_stream:
                    event_type = getattr(event, "type", "")

                    if event_type == "message_start":
                        usage = getattr(getattr(event, "message", None), "usage", None)
                        input_tokens = getattr(usage, "input_tokens", 0) or 0
                        output_tokens = getattr(usage, "output_tokens", 0) or 0
                        cache_read_input_tokens = getattr(usage, "cache_read_input_tokens", 0) or 0
                        cache_creation_input_tokens = getattr(usage, "cache_creation_input_tokens", 0) or 0

                    elif event_type == "content_block_start":
                        index = event.index
                        block = event.content_block
                        block_type = getattr(block, "type", "")
                        if block_type == "thinking":
                            thinking[index] = {
                                "thinking": getattr(block, "thinking", "") or "",
                                "signature": getattr(block, "signature", "") or "",
                            }
                        elif block_type == "tool_use":
                            tool_calls[index] = {
                                "id": block.id,
                                "name": block.name,
                                "json": "",
                                "input": getattr(block, "input", None),
                            }
                            yield ToolCallStart(id=block.id, name=block.name)

                    elif event_type == "content_block_delta":
                        index = event.index
                        delta = event.delta
                        delta_type = getattr(delta, "type", "")
                        if delta_type == "text_delta":
                            yield TextDelta(text=delta.text)
                        elif delta_type == "thinking_delta":
                            value = delta.thinking
                            state = thinking.setdefault(index, {"thinking": "", "signature": ""})
                            state["thinking"] += value
                            yield ThinkingDelta(thinking=value)
                        elif delta_type == "signature_delta":
                            state = thinking.setdefault(index, {"thinking": "", "signature": ""})
                            state["signature"] += delta.signature
                        elif delta_type == "input_json_delta":
                            state = tool_calls[index]
                            state["json"] += delta.partial_json
                            yield ToolCallDelta(id=state["id"], partial_json=delta.partial_json)

                    elif event_type == "content_block_stop":
                        index = event.index
                        if index in thinking:
                            state = thinking.pop(index)
                            yield ThinkingComplete(thinking=state["thinking"], signature=state["signature"])
                        elif index in tool_calls:
                            state = tool_calls.pop(index)
                            yield ToolCallComplete(
                                id=state["id"],
                                name=state["name"],
                                input=decode_tool_input(state["json"], fallback=state["input"]),
                            )

                    elif event_type == "message_delta":
                        stop_reason = getattr(event.delta, "stop_reason", None)
                        usage = getattr(event, "usage", None)
                        output_tokens = getattr(usage, "output_tokens", output_tokens) or output_tokens

                    elif event_type == "message_stop":
                        yield StreamEnd(
                            stop_reason=stop_reason,
                            input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            cache_read_input_tokens=cache_read_input_tokens,
                            cache_creation_input_tokens=cache_creation_input_tokens,
                        )
                        stream_ended = True

            if not stream_ended:
                yield StreamEnd(stop_reason, input_tokens, output_tokens)
