from __future__ import annotations

import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from bigcode.coding import config as config_models
from bigcode.models.messages import (
    ApiMessage,
    AssistantMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from bigcode.coding.context.normalizer import normalize_messages_for_api
from bigcode.models import (
    AnthropicClient,
    ClaudeCompatibleModelClient,
    ModelCapabilities,
    OpenAIClient,
    OpenAICompatibleModelClient,
    ResolvedModel,
    StreamEnd,
    TextDelta,
    ThinkingComplete,
    ToolCallComplete,
    ToolCallDelta,
    ToolCallStart,
    create_client,
)


def model(protocol):
    return ResolvedModel(
        ref="fake/test", provider="fake", model_key="test", model_id="test",
        base_url="https://example.invalid", api_key_env=None, protocol=protocol,
        capabilities=ModelCapabilities(supports_thinking=True),
    )


async def events(*items):
    for item in items:
        yield item


def chunk(*calls, text=None, finish=None):
    delta = NS(content=text, tool_calls=calls)
    return NS(choices=[NS(delta=delta, finish_reason=finish)])


def call(index, arguments, *, id=None, name=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=arguments))


def usage_chunk():
    return NS(choices=[], usage=NS(prompt_tokens=21, completion_tokens=5))


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def chat(self, *chunks, history=(), tools=None):
        create = AsyncMock(return_value=events(*chunks))
        client = OpenAIClient(model("openai"), client=NS(chat=NS(completions=NS(create=create))))
        messages = normalize_messages_for_api("system", list(history), protocol="openai")
        result = [event async for event in client.stream("system", messages, tools)]
        create.assert_awaited_once()
        return create.await_args.kwargs, result

    async def test_chat_function_schemas(self):
        schema = {"type": "object", "properties": {"city": {"type": "string"}}}
        tool = {"name": "weather", "description": "Weather", "input_schema": schema}
        native = {"type": "function", "function": {"name": "ping", "parameters": {"type": "object"}}}
        request, _ = await self.chat(chunk(finish="stop"), tools=[tool, native])
        self.assertEqual(request["tools"], [
            {"type": "function", "function": {"name": "weather", "description": "Weather", "parameters": schema}},
            native,
        ])

    async def test_chat_multiple_calls_and_results_round_trip(self):
        history = [
            UserMessage("compare"),
            AssistantMessage([
                TextBlock(text="checking"),
                ToolUseBlock(id="a", name="weather", input={"city": "Oslo"}),
                ToolUseBlock(id="b", name="weather", input={"city": "Rome"}),
            ]),
            UserMessage([ToolResultBlock(tool_use_id="b", content="sunny")]),
            UserMessage([ToolResultBlock(tool_use_id="a", content="offline", is_error=True)]),
            UserMessage("continue"),
        ]
        request, _ = await self.chat(chunk(finish="stop"), history=history)
        messages = request["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "tool", "tool", "user"])
        self.assertEqual(messages[2]["content"], "checking")
        calls = messages[2]["tool_calls"]
        self.assertEqual([(c["id"], c["type"], c["function"]["name"]) for c in calls], [
            ("a", "function", "weather"), ("b", "function", "weather"),
        ])
        self.assertEqual([json.loads(c["function"]["arguments"]) for c in calls], [{"city": "Oslo"}, {"city": "Rome"}])
        self.assertEqual(messages[3:5], [
            {"role": "tool", "tool_call_id": "b", "content": "sunny"},
            {"role": "tool", "tool_call_id": "a", "content": "ERROR: offline"},
        ])

    async def test_chat_interleaved_call_deltas_and_trailing_usage(self):
        _, result = await self.chat(
            chunk(call(0, '{"x":', id="a", name="first"), call(1, '{"y":', id="b", name="second")),
            chunk(call(1, "2}"), call(0, "1}")),
            chunk(finish="tool_calls"), usage_chunk(),
        )
        self.assertEqual(result, [
            ToolCallStart("a", "first"), ToolCallDelta("a", '{"x":'),
            ToolCallStart("b", "second"), ToolCallDelta("b", '{"y":'),
            ToolCallDelta("b", "2}"), ToolCallDelta("a", "1}"),
            ToolCallComplete("a", "first", {"x": 1}), ToolCallComplete("b", "second", {"y": 2}),
            StreamEnd("tool_use", 21, 5),
        ])

    async def test_chat_waits_for_usage_only_chunk_after_stop(self):
        request, result = await self.chat(chunk(text="done"), chunk(finish="stop"), usage_chunk())
        self.assertTrue(request["stream_options"]["include_usage"])
        self.assertEqual(result, [TextDelta("done"), StreamEnd("end_turn", 21, 5)])

    async def test_anthropic_preserves_thinking_tools_and_usage(self):
        request = {}

        @asynccontextmanager
        async def stream(**kwargs):
            request.update(kwargs)
            yield events(
                NS(type="message_start", message=NS(usage=NS(input_tokens=10, cache_read_input_tokens=4))),
                NS(type="content_block_start", index=0, content_block=NS(type="thinking", thinking="plan")),
                NS(type="content_block_delta", index=0, delta=NS(type="signature_delta", signature="sig")),
                NS(type="content_block_stop", index=0),
                NS(type="content_block_start", index=1, content_block=NS(type="tool_use", id="a", name="ping")),
                NS(type="content_block_delta", index=1, delta=NS(type="input_json_delta", partial_json="{}")),
                NS(type="content_block_stop", index=1),
                NS(type="message_delta", delta=NS(stop_reason="tool_use"), usage=NS(output_tokens=3)),
                NS(type="message_stop"),
            )

        client = AnthropicClient(model("anthropic"), client=NS(messages=NS(stream=stream)))
        messages = normalize_messages_for_api("system", [
            AssistantMessage([ThinkingBlock(thinking="past", signature="old"), TextBlock(text="ok")]),
            UserMessage("ping"),
        ])
        tools = [{"name": "ping", "input_schema": {"type": "object"}}]
        result = [event async for event in client.stream("system", messages, tools)]
        self.assertEqual(request["system"], "system")
        self.assertEqual(request["tools"], tools)
        self.assertEqual(request["messages"][0]["content"][0], {"type": "thinking", "thinking": "past", "signature": "old"})
        self.assertEqual(result, [
            ThinkingComplete("plan", "sig"), ToolCallStart("a", "ping"), ToolCallDelta("a", "{}"),
            ToolCallComplete("a", "ping", {}), StreamEnd("tool_use", 10, 3, cache_read_input_tokens=4),
        ])

    async def test_legacy_complete_call_signatures(self):
        data = {"content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn"}
        messages = [ApiMessage(role="user", content=[{"type": "text", "text": "hello"}])]
        with patch("bigcode.models.claude_compatible.httpx.AsyncClient") as http:
            post = AsyncMock(return_value=NS(raise_for_status=Mock(), json=lambda: data))
            http.return_value.__aenter__.return_value.post = post
            for cls in (ClaudeCompatibleModelClient, OpenAICompatibleModelClient):
                client = cls(model("anthropic"))
                response = await client.complete(messages, [])
                self.assertEqual(response.message.content, [TextBlock(text="done")])
                self.assertEqual(post.await_args.kwargs["json"]["system"], "")
                response = await client.complete("system", messages, [])
                self.assertEqual(response.raw, data)
                self.assertEqual(post.await_args.kwargs["json"]["system"], "system")

    def test_connection_errors_keep_the_provider_and_endpoint(self):
        from bigcode.models.errors import NetworkError
        from bigcode.models.providers._common import sdk_errors

        class FakeSDK:
            class AuthenticationError(Exception):
                pass

            class RateLimitError(Exception):
                pass

            class APIConnectionError(Exception):
                pass

            class APIStatusError(Exception):
                pass

            class APIError(Exception):
                pass

        with self.assertRaises(NetworkError) as caught:
            with sdk_errors(FakeSDK, model("anthropic")):
                try:
                    raise RuntimeError("certificate verify failed: self-signed certificate in certificate chain")
                except RuntimeError as cause:
                    raise FakeSDK.APIConnectionError("Connection error.") from cause

        message = str(caught.exception)
        self.assertIn("fake/test", message)
        self.assertIn("https://example.invalid", message)
        self.assertIn("Connection error.", message)
        self.assertIn("self-signed certificate in certificate chain", message)
        self.assertIn("retry", message)

    def test_factory_and_legacy_imports(self):
        from bigcode.models import client

        self.assertIs(config_models.ResolvedModel, ResolvedModel)
        self.assertIs(config_models.ModelCapabilities, ModelCapabilities)
        self.assertIs(client.OpenAIClient, OpenAIClient)
        self.assertIs(client.AnthropicClient, AnthropicClient)
        self.assertIsInstance(create_client(model("openai")), OpenAIClient)
        self.assertIsInstance(create_client(model("anthropic")), AnthropicClient)
