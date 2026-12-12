from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeAlias


@dataclass(frozen=True, slots=True)
class TextDelta:

    text: str


@dataclass(frozen=True, slots=True)
class ThinkingDelta:

    thinking: str


@dataclass(frozen=True, slots=True)
class ThinkingComplete:

    thinking: str
    signature: str


@dataclass(frozen=True, slots=True)
class ToolCallStart:

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class ToolCallDelta:

    id: str
    partial_json: str


@dataclass(frozen=True, slots=True)
class ToolCallComplete:

    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StreamEnd:

    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


StreamEvent: TypeAlias = (
    TextDelta
    | ThinkingDelta
    | ThinkingComplete
    | ToolCallStart
    | ToolCallDelta
    | ToolCallComplete
    | StreamEnd
)
