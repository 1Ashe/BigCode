from __future__ import annotations

from typing import Any

from bigcode.coding.tools.base import ToolRunResult
from bigcode.engine.jsonutil import to_jsonable

from .attachments import Attachment, wrap_system_reminder
from .messages import (
    ApiMessage,
    AssistantMessage,
    AttachmentMessage,
    ContextSummaryMessage,
    MessageBase,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)


def attachment_to_user_message(att: Attachment) -> UserMessage:
    return UserMessage(wrap_system_reminder(att.text), is_meta=True, origin=att.source)


def normalize_messages_for_api(
    system_prompt: str, messages: list[MessageBase], *, protocol: str = "anthropic"
) -> list[ApiMessage]:
    """Repair and order transcript blocks; providers encode their own wire format."""
    if protocol not in ("anthropic", "openai"):
        raise ValueError(f"Unknown protocol: {protocol}")
    api: list[ApiMessage] = []

    pending_tool_use_ids: set[str] = set()
    for msg in _reorder_attachments_for_api(messages):
        if isinstance(msg, AttachmentMessage):
            if not msg.attachment.text.strip():
                continue
            msg = attachment_to_user_message(msg.attachment)
        if isinstance(msg, UserMessage):
            blocks: list[dict[str, Any]] = []
            text_parts: list[str] = []
            for block in msg.content:
                if isinstance(block, TextBlock):
                    if block.text:
                        text_parts.append(block.text)
                elif isinstance(block, ToolResultBlock):
                    if block.tool_use_id in pending_tool_use_ids:
                        blocks.append(_tool_result_to_api_block(block))
                        pending_tool_use_ids.discard(block.tool_use_id)
                    else:
                        text_parts.append(
                            "Orphaned tool result ignored by API projection "
                            f"for tool_use_id={block.tool_use_id}:\n{_stringify_tool_content(block.content, is_error=block.is_error)}"
                        )
                elif isinstance(block, ToolUseBlock):
                    text_parts.append(f"Unexpected tool_use block in user message: {block.name}")
            if text_parts and pending_tool_use_ids:
                blocks.extend(_missing_tool_result_blocks(pending_tool_use_ids))
                pending_tool_use_ids.clear()
            if text_parts:
                blocks.append({"type": "text", "text": "\n".join(text_parts)})
            if blocks:
                api.append(ApiMessage(role="user", content=blocks))
        elif isinstance(msg, AssistantMessage):
            if pending_tool_use_ids:
                api.append(ApiMessage(role="user", content=_missing_tool_result_blocks(pending_tool_use_ids)))
                pending_tool_use_ids.clear()
            blocks = []
            for block in msg.content:
                if isinstance(block, ThinkingBlock):
                    if block.thinking:
                        blocks.append({"type": "thinking", "thinking": block.thinking, "signature": block.signature})
                elif isinstance(block, TextBlock):
                    if block.text:
                        blocks.append({"type": "text", "text": block.text})
                elif isinstance(block, ToolUseBlock):
                    blocks.append({"type": "tool_use", "id": block.id, "name": block.name, "input": to_jsonable(block.input)})
                    pending_tool_use_ids.add(block.id)
            if blocks:
                api.append(ApiMessage(role="assistant", content=blocks))
        elif isinstance(msg, ContextSummaryMessage):
            if pending_tool_use_ids:
                api.append(ApiMessage(role="user", content=_missing_tool_result_blocks(pending_tool_use_ids)))
                pending_tool_use_ids.clear()
            api.append(ApiMessage(role="user", content=[{"type": "text", "text": wrap_system_reminder(msg.summary)}]))
    if pending_tool_use_ids:
        api.append(ApiMessage(role="user", content=_missing_tool_result_blocks(pending_tool_use_ids)))
    return _merge_adjacent_users(api)


def tool_run_result_to_message(result: ToolRunResult[Any]) -> UserMessage:
    content: Any = result.error_message if result.is_error else (result.output.data if result.output else "")
    artifact_metadata = _artifact_metadata(result)
    if artifact_metadata:
        if isinstance(content, dict):
            content = {**content, **artifact_metadata}
        else:
            content = {"result": content, **artifact_metadata}
    return UserMessage([ToolResultBlock(tool_use_id=result.tool_use_id, content=to_jsonable(content), is_error=result.is_error)], is_meta=True, origin="tool")


def _artifact_metadata(result: ToolRunResult[Any]) -> dict[str, Any]:
    metadata = dict(result.metadata)
    if result.output:
        metadata.update(result.output.metadata)
    out: dict[str, Any] = {}
    for key in ("artifact_path", "original_chars"):
        if key in metadata:
            out[key] = metadata[key]
    return out


def _stringify_tool_content(content: Any, *, is_error: bool) -> str:
    prefix = "ERROR: " if is_error else ""
    if isinstance(content, str):
        return prefix + content
    return prefix + str(to_jsonable(content))


def _tool_result_to_api_block(result: ToolResultBlock) -> dict[str, Any]:
    return {
        "type": "tool_result",
        "tool_use_id": result.tool_use_id,
        "content": _stringify_tool_content(result.content, is_error=result.is_error),
        "is_error": result.is_error,
    }


def _missing_tool_result_blocks(tool_use_ids: set[str]) -> list[dict[str, Any]]:
    return [
        {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": "ERROR: Tool result missing from transcript.",
            "is_error": True,
        }
        for tool_use_id in sorted(tool_use_ids)
    ]


def _merge_adjacent_users(messages: list[ApiMessage]) -> list[ApiMessage]:
    merged: list[ApiMessage] = []
    for msg in messages:
        if merged and msg.role == "user" and merged[-1].role == "user":
            merged[-1].content = _hoist_tool_result_blocks([*merged[-1].content, *msg.content])
        else:
            merged.append(msg)
    return merged


def _reorder_attachments_for_api(messages: list[MessageBase]) -> list[MessageBase]:
    result: list[MessageBase] = []
    pending: list[AttachmentMessage] = []
    for message in reversed(messages):
        if isinstance(message, AttachmentMessage):
            pending.append(message)
            continue
        if pending and _is_attachment_stop_point(message):
            result.extend(pending)
            result.append(message)
            pending.clear()
        else:
            result.append(message)
    result.extend(pending)
    result.reverse()
    return result


def _is_attachment_stop_point(message: MessageBase) -> bool:
    if isinstance(message, AssistantMessage):
        return True
    return (
        isinstance(message, UserMessage)
        and bool(message.content)
        and isinstance(message.content[0], ToolResultBlock)
    )


def _hoist_tool_result_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tool_results = [block for block in blocks if block.get("type") == "tool_result"]
    others = [block for block in blocks if block.get("type") != "tool_result"]
    return [*tool_results, *others]
