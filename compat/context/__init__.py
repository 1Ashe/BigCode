"""Legacy path for ``bigcode.coding.context``: its names, with submodules resolved through this package."""

from bigcode.coding.context import *  # noqa: F401,F403

__all__ = [
    "ApiMessage",
    "AssistantMessage",
    "Attachment",
    "AttachmentMessage",
    "CompactRecordMessage",
    "ContextSummaryMessage",
    "MessageBase",
    "SystemMessage",
    "SystemPromptMessage",
    "TextBlock",
    "ThinkingBlock",
    "ToolResultBlock",
    "ToolUseBlock",
    "UserMessage",
    "wrap_system_reminder",
]
