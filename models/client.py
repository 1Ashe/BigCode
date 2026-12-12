from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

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
from .types import ModelProtocol, ResolvedModel

if TYPE_CHECKING:
    from .providers.anthropic import AnthropicClient
    from .providers.openai import OpenAIClient


def has_auth_header(headers: dict[str, str]) -> bool:
    lowered = {key.lower() for key in headers}
    return bool(lowered.intersection({"x-api-key", "authorization", "api-key"}))


class LLMClient(ABC):
    def __init__(self, model: ResolvedModel) -> None:
        self.model = model
        self.max_output_tokens = model.max_output_tokens or 4096

    @abstractmethod
    def stream(
        self,
        system_prompt: str,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream deltas and tool calls, then a single StreamEnd with final usage."""
        raise NotImplementedError


def _client_type(protocol: ModelProtocol) -> type[LLMClient]:
    if protocol == "anthropic":
        from .providers.anthropic import AnthropicClient

        return AnthropicClient
    if protocol == "openai":
        from .providers.openai import OpenAIClient

        return OpenAIClient
    raise ValueError(f"Unknown model protocol: {protocol}")


def create_client(model: ResolvedModel) -> LLMClient:
    return _client_type(model.protocol)(model)


def __getattr__(name: str) -> Any:
    # Preserve imports from models.client without loading either SDK with the contract.
    if name == "AnthropicClient":
        return _client_type("anthropic")
    if name == "OpenAIClient":
        return _client_type("openai")
    raise AttributeError(name)
