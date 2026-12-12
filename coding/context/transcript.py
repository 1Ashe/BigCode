from __future__ import annotations

import time
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bigcode.coding.ports import TranscriptJournal
from bigcode.engine.jsonutil import to_jsonable

from .attachments import Attachment
from .messages import (
    AssistantMessage,
    AttachmentMessage,
    CompactRecordMessage,
    ContextSummaryMessage,
    MessageBase,
    SystemMessage,
    SystemPromptMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)


@dataclass
class SessionState:

    model: str | None = None
    permission_mode: str = "default"
    cwd: str = ""
    active_skills: dict[str, str] = field(default_factory=dict)
    loaded_skills: set[str] = field(default_factory=set)
    last_verification: dict[str, Any] | None = None
    tool_budget_seen_ids: set[str] = field(default_factory=set)
    tool_budget_replacements: dict[str, str] = field(default_factory=dict)
    read_file_snapshots: list[dict[str, Any]] = field(default_factory=list)
    compact_turn_index: int = 0
    compact_step_index: int = 0
    compact_snip_applied_turn: int | None = None
    compact_auto_failures: int = 0
    task_list_id: str | None = None
    team_name: str | None = None
    teammate_name: str | None = None
    team_role: str | None = None
    plan_state: dict[str, Any] = field(default_factory=dict)
    seen_metadata_types: set[str] = field(default_factory=set, repr=False)


@dataclass
class TranscriptReplayResult:

    messages: list[MessageBase]
    state: SessionState
    bad_line_count: int = 0
    skipped_entry_count: int = 0
    truncated_message_count: int = 0


class Transcript:
    def __init__(self, path: Path, journal: TranscriptJournal) -> None:
        self.path = path
        self._journal = journal

    def append(self, message: Any) -> None:
        self.append_message(message)

    def append_message(self, message: Any) -> None:
        self._journal.append_row(self.path, serialize_message(message))

    def append_metadata(self, metadata_type: str, payload: dict[str, Any]) -> None:
        self._journal.append_row(
            self.path,
            {
                "type": "metadata",
                "metadata_type": metadata_type,
                "timestamp": time.time(),
                "payload": to_jsonable(payload),
            },
        )

    def load(self) -> list[Any]:
        return self.replay().messages

    def replay(self) -> TranscriptReplayResult:
        messages: list[MessageBase] = []
        state = SessionState()
        bad_line_count = 0
        skipped_entry_count = 0
        for row, error in self._journal.read_rows(self.path):
            if error:
                bad_line_count += 1
                continue
            if not isinstance(row, dict):
                skipped_entry_count += 1
                continue
            if row.get("message_class"):
                msg = deserialize_message(row)
                if isinstance(msg, MessageBase):
                    messages.append(msg)
                else:
                    skipped_entry_count += 1
                continue
            if row.get("type") == "metadata":
                if not _apply_metadata_row(state, row):
                    skipped_entry_count += 1
                continue
            skipped_entry_count += 1

        deduped, duplicate_count = _dedupe_messages_first_wins(messages)
        truncated = truncate_to_complete_tool_chain(_drop_trailing_thinking_only_assistant(deduped))
        return TranscriptReplayResult(
            messages=truncated,
            state=state,
            bad_line_count=bad_line_count,
            skipped_entry_count=skipped_entry_count + duplicate_count,
            truncated_message_count=len(deduped) - len(truncated),
        )


def serialize_message(message: Any) -> dict[str, Any]:
    data = to_jsonable(message)
    data["message_class"] = type(message).__name__
    return data


def deserialize_message(row: dict[str, Any]) -> Any | None:
    cls = row.get("message_class")
    identity = {
        "uuid": str(row.get("uuid") or "") or None,
        "timestamp": _float_or_none(row.get("timestamp")),
    }
    if cls == "UserMessage":
        blocks = [_block_from_dict(b) for b in row.get("content") or []]
        return UserMessage(
            [b for b in blocks if b is not None],
            is_meta=bool(row.get("is_meta")),
            origin=row.get("origin", "user"),
            **identity,
        )
    if cls == "AssistantMessage":
        blocks = [_block_from_dict(b) for b in row.get("content") or []]
        return AssistantMessage(
            [b for b in blocks if b is not None],
            model=row.get("model"),
            stop_reason=row.get("stop_reason"),
            usage=row.get("usage") or {},
            **identity,
        )
    if cls == "SystemMessage":
        return SystemMessage(
            str(row.get("content") or ""),
            subtype=str(row.get("subtype") or "info"),
            level=str(row.get("level") or "info"),
            **identity,
        )
    if cls == "SystemPromptMessage":
        return SystemPromptMessage(
            str(row.get("prompt") or ""),
            **identity,
        )
    if cls == "AttachmentMessage":
        attachment = _attachment_from_dict(row.get("attachment") or {})
        if attachment is None:
            return None
        return AttachmentMessage(attachment, **identity)
    if cls == "ContextSummaryMessage":
        return ContextSummaryMessage(str(row.get("summary") or ""), **identity)
    if cls == "CompactRecordMessage":
        compact_type = row.get("compact_type")
        if compact_type not in {"snip", "time_micro", "collapse", "auto"}:
            return None
        return CompactRecordMessage(
            compact_type,
            covered_message_ids=_string_list(row.get("covered_message_ids")),
            superseded_record_ids=_string_list(row.get("superseded_record_ids")),
            cleared_tool_use_ids=_string_list(row.get("cleared_tool_use_ids")),
            summary=str(row["summary"]) if row.get("summary") is not None else None,
            tokens_before=_int_or_zero(row.get("tokens_before")),
            tokens_after=_int_or_zero(row.get("tokens_after")),
            created_step=_int_or_zero(row.get("created_step")),
            created_turn=_int_or_zero(row.get("created_turn")),
            **identity,
        )
    return None


def truncate_to_complete_tool_chain(messages: list[MessageBase]) -> list[MessageBase]:
    # An interrupted batch can be in the middle of an append-only transcript.
    # Match block positions, not just IDs: later turns may reuse a call ID.
    pending: dict[str, tuple[int, int]] = {}
    paired: set[tuple[int, int]] = set()
    for index, msg in enumerate(messages):
        if isinstance(msg, AssistantMessage):
            pending.clear()
            for pos, block in enumerate(msg.content):
                if isinstance(block, ToolUseBlock) and block.id:
                    pending.setdefault(block.id, (index, pos))
        elif isinstance(msg, UserMessage):
            for pos, block in enumerate(msg.content):
                if isinstance(block, ToolResultBlock):
                    call = pending.pop(block.tool_use_id, None)
                    if call is not None:
                        paired.add(call)
                        paired.add((index, pos))
            if any(isinstance(block, TextBlock) for block in msg.content):
                pending.clear()

    complete: list[MessageBase] = []
    for index, msg in enumerate(messages):
        if isinstance(msg, (AssistantMessage, UserMessage)):
            content = [
                block for pos, block in enumerate(msg.content)
                if not isinstance(block, (ToolUseBlock, ToolResultBlock)) or (index, pos) in paired
            ]
            if len(content) != len(msg.content):
                if not content or all(isinstance(block, ThinkingBlock) for block in content):
                    continue
                msg = copy(msg)
                msg.content = content
        complete.append(msg)
    return complete


def _apply_metadata_row(state: SessionState, row: dict[str, Any]) -> bool:
    metadata_type = row.get("metadata_type")
    payload = row.get("payload") or {}
    if not isinstance(metadata_type, str) or not isinstance(payload, dict):
        return False
    state.seen_metadata_types.add(metadata_type)
    if metadata_type == "session_started":
        if payload.get("model"):
            state.model = str(payload["model"])
            state.seen_metadata_types.add("model_set")
        if payload.get("cwd"):
            state.cwd = str(payload["cwd"])
            state.seen_metadata_types.add("cwd_set")
        if payload.get("task_list_id"):
            state.task_list_id = str(payload["task_list_id"])
            state.seen_metadata_types.add("task_list_id_set")
        if payload.get("permission_mode"):
            state.permission_mode = str(payload["permission_mode"])
            state.seen_metadata_types.add("permission_mode_set")
        return True
    if metadata_type == "model_set":
        model = payload.get("model") or payload.get("model_ref")
        state.model = str(model) if model else None
        return True
    if metadata_type == "permission_mode_set":
        mode = payload.get("permission_mode") or payload.get("mode")
        if isinstance(mode, str):
            state.permission_mode = mode
        return True
    if metadata_type == "cwd_set":
        cwd = payload.get("cwd")
        if isinstance(cwd, str):
            state.cwd = cwd
        return True
    if metadata_type == "active_skills_set":
        skills = payload.get("active_skills") or payload.get("skills") or {}
        state.active_skills = {
            str(k): str(v) for k, v in skills.items()
            if isinstance(k, str) and isinstance(v, str)
        } if isinstance(skills, dict) else {}
        return True
    if metadata_type == "loaded_skill_added":
        name = payload.get("name") or payload.get("skill")
        if isinstance(name, str) and name:
            state.loaded_skills.add(name)
        for item in payload.get("loaded_skills") or []:
            if isinstance(item, str) and item:
                state.loaded_skills.add(item)
        return True
    if metadata_type == "last_verification_set":
        verification = payload.get("last_verification", payload)
        state.last_verification = dict(verification) if isinstance(verification, dict) else None
        return True
    if metadata_type == "tool_budget_state_set":
        state.tool_budget_seen_ids = {
            str(item) for item in payload.get("seen_ids", payload.get("tool_budget_seen_ids", []))
            if isinstance(item, str)
        }
        replacements = payload.get("replacements", payload.get("tool_budget_replacements", {}))
        state.tool_budget_replacements = {
            str(k): str(v) for k, v in replacements.items()
            if isinstance(k, str) and isinstance(v, str)
        } if isinstance(replacements, dict) else {}
        return True
    if metadata_type == "read_file_state_snapshot":
        snapshots = payload.get("read_file_snapshots", payload.get("snapshots", []))
        state.read_file_snapshots = [item for item in snapshots if isinstance(item, dict)] if isinstance(snapshots, list) else []
        return True
    if metadata_type == "team_state_set":
        state.team_name = str(payload["team_name"]) if payload.get("team_name") else None
        state.teammate_name = str(payload["teammate_name"]) if payload.get("teammate_name") else None
        state.team_role = str(payload["team_role"]) if payload.get("team_role") else None
        return True
    if metadata_type == "compact_state_set":
        state.compact_turn_index = _int_or_zero(payload.get("turn_index", payload.get("compact_turn_index")))
        state.compact_step_index = _int_or_zero(payload.get("step_index", payload.get("compact_step_index")))
        state.compact_auto_failures = _int_or_zero(payload.get("auto_compact_failures", payload.get("compact_auto_failures")))
        snip = payload.get("snip_applied_turn", payload.get("compact_snip_applied_turn"))
        state.compact_snip_applied_turn = _int_or_none(snip)
        return True
    if metadata_type == "task_list_id_set":
        task_list_id = payload.get("task_list_id")
        state.task_list_id = str(task_list_id) if task_list_id else None
        return True
    if metadata_type == "plan_state_set":
        _apply_plan_state_snapshot(state, payload.get("plan_state", payload))
        return True
    if metadata_type == "session_state_snapshot":
        _apply_session_state_snapshot(state, payload)
        return True
    return False


def _apply_session_state_snapshot(state: SessionState, payload: dict[str, Any]) -> None:
    if "model" in payload:
        state.model = str(payload["model"]) if payload.get("model") else None
        state.seen_metadata_types.add("model_set")
    if "permission_mode" in payload and payload.get("permission_mode"):
        state.permission_mode = str(payload["permission_mode"])
        state.seen_metadata_types.add("permission_mode_set")
    if "cwd" in payload and payload.get("cwd"):
        state.cwd = str(payload["cwd"])
        state.seen_metadata_types.add("cwd_set")
    if "task_list_id" in payload:
        state.task_list_id = str(payload["task_list_id"]) if payload.get("task_list_id") else None
        state.seen_metadata_types.add("task_list_id_set")
    active_skills = payload.get("active_skills")
    if isinstance(active_skills, dict):
        state.active_skills = {
            str(k): str(v) for k, v in active_skills.items()
            if isinstance(k, str) and isinstance(v, str)
        }
        state.seen_metadata_types.add("active_skills_set")
    loaded_skills = payload.get("loaded_skills")
    if isinstance(loaded_skills, list):
        state.loaded_skills = {str(item) for item in loaded_skills if isinstance(item, str)}
        state.seen_metadata_types.add("loaded_skill_added")
    last_verification = payload.get("last_verification")
    if "last_verification" in payload and (last_verification is None or isinstance(last_verification, dict)):
        state.last_verification = last_verification
        state.seen_metadata_types.add("last_verification_set")
    tool_seen = payload.get("tool_budget_seen_ids")
    if isinstance(tool_seen, list):
        state.tool_budget_seen_ids = {str(item) for item in tool_seen if isinstance(item, str)}
        state.seen_metadata_types.add("tool_budget_state_set")
    tool_replacements = payload.get("tool_budget_replacements")
    if isinstance(tool_replacements, dict):
        state.tool_budget_replacements = {
            str(k): str(v) for k, v in tool_replacements.items()
            if isinstance(k, str) and isinstance(v, str)
        }
        state.seen_metadata_types.add("tool_budget_state_set")
    read_file_snapshots = payload.get("read_file_snapshots")
    if isinstance(read_file_snapshots, list):
        state.read_file_snapshots = [item for item in read_file_snapshots if isinstance(item, dict)]
        state.seen_metadata_types.add("read_file_state_snapshot")
    compact_keys = {"compact_turn_index", "compact_step_index", "compact_auto_failures", "compact_snip_applied_turn"}
    if any(key in payload for key in compact_keys):
        state.compact_turn_index = _int_or_zero(payload.get("compact_turn_index"))
        state.compact_step_index = _int_or_zero(payload.get("compact_step_index"))
        state.compact_auto_failures = _int_or_zero(payload.get("compact_auto_failures"))
        state.compact_snip_applied_turn = _int_or_none(payload.get("compact_snip_applied_turn"))
        state.seen_metadata_types.add("compact_state_set")
    for key in ("team_name", "teammate_name", "team_role"):
        if key in payload:
            setattr(state, key, str(payload[key]) if payload.get(key) else None)
            state.seen_metadata_types.add("team_state_set")
    _apply_plan_state_snapshot(state, payload.get("plan_state"))


def _apply_plan_state_snapshot(state: SessionState, plan_state: Any) -> None:
    if not isinstance(plan_state, dict):
        return
    state.plan_state = dict(plan_state)
    state.seen_metadata_types.add("plan_state_set")


def _dedupe_messages_first_wins(messages: list[MessageBase]) -> tuple[list[MessageBase], int]:
    seen: set[str] = set()
    out: list[MessageBase] = []
    duplicates = 0
    for msg in messages:
        if msg.uuid in seen:
            duplicates += 1
            continue
        seen.add(msg.uuid)
        out.append(msg)
    return out, duplicates


def _drop_trailing_thinking_only_assistant(messages: list[MessageBase]) -> list[MessageBase]:
    if not messages:
        return messages
    last = messages[-1]
    if not isinstance(last, AssistantMessage):
        return messages
    if last.content and all(isinstance(block, ThinkingBlock) for block in last.content):
        return messages[:-1]
    return messages


def _block_from_dict(data: dict[str, Any]) -> Any | None:
    if not isinstance(data, dict):
        return None
    typ = data.get("type")
    if typ == "text":
        return TextBlock(text=data.get("text", ""))
    if typ == "thinking":
        return ThinkingBlock(thinking=data.get("thinking", ""), signature=data.get("signature", ""))
    if typ == "tool_use":
        return ToolUseBlock(id=data.get("id", ""), name=data.get("name", ""), input=data.get("input") or {})
    if typ == "tool_result":
        return ToolResultBlock(tool_use_id=data.get("tool_use_id", ""), content=data.get("content"), is_error=bool(data.get("is_error")))
    return None


def _attachment_from_dict(data: Any) -> Attachment | None:
    if not isinstance(data, dict):
        return None
    return Attachment(
        type=str(data.get("type") or "attachment"),
        text=str(data.get("text") or ""),
        source=str(data.get("source") or "Attachment"),
        metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
    )


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str)]


def _int_or_zero(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
