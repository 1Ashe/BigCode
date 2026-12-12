from __future__ import annotations

from .claude_compatible import ClaudeCompatibleModelClient, ModelResponse


class OpenAICompatibleModelClient(ClaudeCompatibleModelClient):
    pass


__all__ = ["OpenAICompatibleModelClient", "ModelResponse"]
