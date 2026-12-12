from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from bigcode.models.ids import new_id


class TextBlock(BaseModel):
    """一段普通文本内容块。

    用户消息和助手消息都可以包含 TextBlock。
    """
    type: Literal["text"] = "text"
    text: str


class ToolUseBlock(BaseModel):
    """助手请求调用工具的内容块。

    id 会和后续 ToolResultBlock.tool_use_id 对应。
    """
    type: Literal["tool_use"] = "tool_use"
    id: str
    name: str
    input: dict[str, Any] = Field(default_factory=dict)


class ThinkingBlock(BaseModel):
    """Anthropic thinking 内容块。

    signature 是 Provider 返回的校验串，重放到 Anthropic 历史时需要保留。
    """
    type: Literal["thinking"] = "thinking"
    thinking: str
    signature: str = ""


class ToolResultBlock(BaseModel):
    """工具执行结果内容块。

    它通常出现在 meta UserMessage 中，用来把工具输出回传给模型。
    """
    type: Literal["tool_result"] = "tool_result"
    tool_use_id: str
    content: Any
    is_error: bool = False


ContentBlock = TextBlock | ThinkingBlock | ToolUseBlock | ToolResultBlock


@dataclass
class MessageBase:
    type: str
    uuid: str = field(default_factory=lambda: new_id("msg"))
    timestamp: float = field(default_factory=time.time)
    is_meta: bool = False
    origin: str = "user"


@dataclass
class UserMessage(MessageBase):
    content: list[ContentBlock] = field(default_factory=list)

    def __init__(
        self,
        content: str | list[ContentBlock],
        *,
        is_meta: bool = False,
        origin: str = "user",
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="user",
            uuid=uuid or new_id("msg"),
            timestamp=time.time() if timestamp is None else timestamp,
            is_meta=is_meta,
            origin=origin,
        )
        self.content = [TextBlock(text=content)] if isinstance(content, str) else content


@dataclass
class AssistantMessage(MessageBase):
    content: list[ContentBlock] = field(default_factory=list)
    model: str | None = None
    stop_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    def __init__(
        self,
        content: list[ContentBlock],
        *,
        model: str | None = None,
        stop_reason: str | None = None,
        usage: dict[str, Any] | None = None,
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="assistant",
            uuid=uuid or new_id("msg"),
            timestamp=time.time() if timestamp is None else timestamp,
            origin="model",
        )
        self.content = content
        self.model = model
        self.stop_reason = stop_reason
        self.usage = usage or {}


class ApiMessage(BaseModel):
    """发给 Claude Messages API 的消息模型。

    它只保留 role 和 content，结构比 BigCode 内部消息更简单。
    """
    role: Literal["user", "assistant"]
    content: list[dict[str, Any]]


def text_from_blocks(blocks: list[ContentBlock]) -> str:
    return "\n".join(block.text for block in blocks if isinstance(block, TextBlock))
