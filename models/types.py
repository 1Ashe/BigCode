from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


ModelProtocol = Literal["anthropic", "openai"]


@dataclass(frozen=True)
class ModelCapabilities:
    supports_images: bool = False
    supports_tools: bool = True
    supports_parallel_tool_calls: bool = False
    supports_thinking: bool = False


@dataclass(frozen=True)
class ResolvedModel:
    ref: str
    provider: str
    model_key: str
    model_id: str
    base_url: str
    api_key_env: str | None
    protocol: ModelProtocol = "anthropic"
    default_headers: dict[str, str] = field(default_factory=dict)
    capabilities: ModelCapabilities = field(default_factory=ModelCapabilities)
    context_window: int | None = None
    max_output_tokens: int | None = None
    temperature: float | None = None
    thinking: bool = False
    provider_type: str = "claude-compatible"
