from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

from bigcode.models.messages import (
    ApiMessage, AssistantMessage, ContentBlock, MessageBase, TextBlock, ThinkingBlock,
    ToolResultBlock, ToolUseBlock, UserMessage, text_from_blocks,
)
from bigcode.models.ids import new_id
from .attachments import Attachment

CompactType = Literal["snip", "time_micro", "collapse", "auto"]


@dataclass
class SystemMessage(MessageBase):
    content: str = ""
    subtype: str = "info"
    level: str = "info"

    def __init__(
        self,
        content: str,
        *,
        subtype: str = "info",
        level: str = "info",
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="system",
            uuid=uuid or new_id("msg"),
            timestamp=time.time() if timestamp is None else timestamp,
            origin="system",
        )
        self.content = content
        self.subtype = subtype
        self.level = level


@dataclass
class AttachmentMessage(MessageBase):
    attachment: Attachment = field(default_factory=lambda: Attachment(type="empty", text=""))

    def __init__(
        self,
        attachment: Attachment,
        *,
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="attachment",
            uuid=uuid or new_id("msg"),
            timestamp=time.time() if timestamp is None else timestamp,
            is_meta=True,
            origin=attachment.source,
        )
        self.attachment = attachment


@dataclass
class ContextSummaryMessage(MessageBase):
    summary: str = ""

    def __init__(
        self,
        summary: str,
        *,
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="context_summary",
            uuid=uuid or new_id("msg"),
            timestamp=time.time() if timestamp is None else timestamp,
            is_meta=True,
            origin="compact",
        )
        self.summary = summary


@dataclass
class CompactRecordMessage(MessageBase):

    compact_type: CompactType = "snip"
    covered_message_ids: list[str] = field(default_factory=list)
    superseded_record_ids: list[str] = field(default_factory=list)
    cleared_tool_use_ids: list[str] = field(default_factory=list)
    summary: str | None = None
    tokens_before: int = 0
    tokens_after: int = 0
    created_step: int = 0
    created_turn: int = 0

    def __init__(
        self,
        compact_type: CompactType,
        *,
        covered_message_ids: list[str] | None = None,
        superseded_record_ids: list[str] | None = None,
        cleared_tool_use_ids: list[str] | None = None,
        summary: str | None = None,
        tokens_before: int = 0,
        tokens_after: int = 0,
        created_step: int = 0,
        created_turn: int = 0,
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="compact_record",
            uuid=uuid or new_id("compact"),
            timestamp=time.time() if timestamp is None else timestamp,
            is_meta=True,
            origin="compact",
        )
        self.compact_type = compact_type
        self.covered_message_ids = list(covered_message_ids or [])
        self.superseded_record_ids = list(superseded_record_ids or [])
        self.cleared_tool_use_ids = list(cleared_tool_use_ids or [])
        self.summary = summary
        self.tokens_before = tokens_before
        self.tokens_after = tokens_after
        self.created_step = created_step
        self.created_turn = created_turn


@dataclass
class SystemPromptMessage(MessageBase):

    prompt: str = ""

    def __init__(
        self,
        prompt: str,
        *,
        uuid: str | None = None,
        timestamp: float | None = None,
    ) -> None:
        super().__init__(
            type="system_prompt",
            uuid=uuid or new_id("system_prompt"),
            timestamp=time.time() if timestamp is None else timestamp,
            is_meta=True,
            origin="system",
        )
        self.prompt = prompt
