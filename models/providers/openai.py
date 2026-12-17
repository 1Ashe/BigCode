from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from ..client import LLMClient
from ..errors import LLMError
from ..events import StreamEnd, StreamEvent, TextDelta, ToolCallComplete, ToolCallDelta, ToolCallStart
from ..messages import ApiMessage
from ..types import ResolvedModel
from ._common import decode_tool_input, message_to_dict, sdk_errors, sdk_options, validate_credentials

try:
    import openai
except ImportError:
    openai = None


def _openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for tool in tools:
        if tool.get("type") == "function" and "function" in tool:
            normalized.append(dict(tool))
            continue
        function = {
            "name": tool["name"],
            "parameters": tool.get("input_schema", tool.get("parameters", {"type": "object"})),
        }
        if tool.get("description"):
            function["description"] = tool["description"]
        if "strict" in tool:
            function["strict"] = tool["strict"]
        normalized.append({"type": "function", "function": function})
    return normalized


def _chat_messages(message: ApiMessage) -> list[dict[str, Any]]:
    text = "\n".join(block["text"] for block in message.content if block["type"] == "text")
    if message.role == "user":
        results = [
            {"role": "tool", "tool_call_id": block["tool_use_id"], "content": block["content"]}
            for block in message.content if block["type"] == "tool_result"
        ]
        if text:
            results.append({"role": "user", "content": text})
        return results

    calls = [
        {
            "id": block["id"],
            "type": "function",
            "function": {
                "name": block["name"],
                "arguments": json.dumps(block["input"], ensure_ascii=False, separators=(",", ":")),
            },
        }
        for block in message.content if block["type"] == "tool_use"
    ]
    if calls:
        return [{"role": "assistant", "content": text or None, "tool_calls": calls}]
    return [{"role": "assistant", "content": text}] if text else []


class OpenAIClient(LLMClient):
    def __init__(self, model: ResolvedModel, *, client: Any | None = None) -> None:
        super().__init__(model)
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            if openai is None:
                raise LLMError("OpenAI Python SDK 未安装，请安装项目依赖后再使用 openai 协议。")
            self._client = openai.AsyncOpenAI(**sdk_options(self.model))
        return self._client

    def _build_messages(self, system_prompt: str, messages: list[Any]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        if system_prompt:
            result.append({"role": "system", "content": system_prompt})
        for message in messages:
            if isinstance(message, ApiMessage):
                result.extend(_chat_messages(message))
            else:
                result.append(message_to_dict(message))
        return result

    def _request_kwargs(
        self,
        system_prompt: str,
        messages: list[Any],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model.model_id,
            "messages": self._build_messages(system_prompt, messages),
            "max_tokens": self.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools and self.model.capabilities.supports_tools:
            kwargs["tools"] = _openai_tools(tools)
        if self.model.temperature is not None:
            kwargs["temperature"] = self.model.temperature
        return kwargs

    @staticmethod
    def _stop_reason(finish_reason: str | None) -> str:
        if finish_reason == "tool_calls":
            return "tool_use"
        if finish_reason == "length":
            return "max_tokens"
        if finish_reason == "stop":
            return "end_turn"
        return finish_reason or "end_turn"

    async def stream(
        self,
        system_prompt: str,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        validate_credentials(self.model)
        tool_calls: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        input_tokens = 0
        output_tokens = 0

        with sdk_errors(openai, self.model):
            client = self._get_client()
            kwargs = self._request_kwargs(system_prompt, messages, tools or [])
            response_stream = await client.chat.completions.create(**kwargs)
            async for chunk in response_stream:
                # include_usage adds a final chunk with no choices, after finish_reason.
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
                    output_tokens = getattr(usage, "completion_tokens", 0) or 0

                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                choice = choices[0]
                finish_reason = getattr(choice, "finish_reason", None) or finish_reason
                delta = getattr(choice, "delta", None)
                content = getattr(delta, "content", None)
                if content:
                    yield TextDelta(text=content)

                for call in getattr(delta, "tool_calls", None) or []:
                    index = getattr(call, "index", 0)
                    function = getattr(call, "function", None)
                    if index not in tool_calls:
                        call_id = getattr(call, "id", None)
                        if not call_id:
                            continue
                        name = getattr(function, "name", None) or ""
                        tool_calls[index] = {"id": call_id, "name": name, "json": ""}
                        yield ToolCallStart(id=call_id, name=name)
                    state = tool_calls[index]
                    arguments = getattr(function, "arguments", None)
                    if arguments:
                        state["json"] += arguments
                        yield ToolCallDelta(id=state["id"], partial_json=arguments)

                if finish_reason == "tool_calls":
                    for index in sorted(tool_calls):
                        state = tool_calls[index]
                        yield ToolCallComplete(
                            id=state["id"], name=state["name"], input=decode_tool_input(state["json"])
                        )
                    tool_calls.clear()

        yield StreamEnd(self._stop_reason(finish_reason), input_tokens, output_tokens)
