from __future__ import annotations

from typing import TYPE_CHECKING, Any

from . import client
from .client import LLMClient, create_client, has_auth_header
from .errors import AuthenticationError, LLMError, NetworkError, RateLimitError
from .events import (
    StreamEnd,
    StreamEvent,
    TextDelta,
    ThinkingComplete,
    ThinkingDelta,
    ToolCallComplete,
    ToolCallDelta,
    ToolCallStart,
)
from .types import ModelCapabilities, ModelProtocol, ResolvedModel

if TYPE_CHECKING:
    from .claude_compatible import ClaudeCompatibleModelClient
    from .client import AnthropicClient, OpenAIClient
    from .openai_compatible import OpenAICompatibleModelClient


__all__ = [
    "AnthropicClient",
    "AuthenticationError",
    "ClaudeCompatibleModelClient",
    "LLMClient",
    "LLMError",
    "ModelCapabilities",
    "ModelProtocol",
    "NetworkError",
    "OpenAIClient",
    "OpenAICompatibleModelClient",
    "RateLimitError",
    "ResolvedModel",
    "StreamEnd",
    "StreamEvent",
    "TextDelta",
    "ThinkingComplete",
    "ThinkingDelta",
    "ToolCallComplete",
    "ToolCallDelta",
    "ToolCallStart",
    "create_client",
    "has_auth_header",
]


def __getattr__(name: str) -> Any:
    if name in {"AnthropicClient", "OpenAIClient"}:
        return getattr(client, name)
    if name == "ClaudeCompatibleModelClient":
        from .claude_compatible import ClaudeCompatibleModelClient

        return ClaudeCompatibleModelClient
    if name == "OpenAICompatibleModelClient":
        from .openai_compatible import OpenAICompatibleModelClient

        return OpenAICompatibleModelClient
    raise AttributeError(name)
