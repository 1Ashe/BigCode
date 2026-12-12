from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal, Union


def _now() -> float:
    return time.time()


@dataclass(frozen=True)
class StreamEvent:
    session_id: str
    text: str
    event_type: Literal["stream"] = "stream"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StatusEvent:
    session_id: str
    status: str
    event_type: Literal["status"] = "status"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ErrorEvent:
    session_id: str
    message: str
    event_type: Literal["error"] = "error"
    timestamp: float = field(default_factory=_now)
    tool_use_id: str | None = None
    tool_name: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolStarted:
    session_id: str
    tool_use_id: str
    tool_name: str
    event_type: Literal["tool_started"] = "tool_started"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolProgress:
    session_id: str
    tool_use_id: str
    tool_name: str
    progress: Any
    event_type: Literal["tool_progress"] = "tool_progress"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolCompleted:
    session_id: str
    tool_use_id: str
    tool_name: str
    is_error: bool
    duration_ms: int
    event_type: Literal["tool_completed"] = "tool_completed"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PermissionRequested:

    session_id: str
    tool_use_id: str
    tool_name: str
    summary: str
    event_type: Literal["permission_requested"] = "permission_requested"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PermissionResolved:

    session_id: str
    tool_use_id: str
    tool_name: str
    approved: bool
    source: str
    event_type: Literal["permission_resolved"] = "permission_resolved"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TurnCompleted:
    session_id: str
    assistant_text: str
    stop_reason: Literal["end_turn", "max_steps", "unknown_tool_limit", "cancelled"]
    tool_result_count: int
    event_type: Literal["turn_completed"] = "turn_completed"
    timestamp: float = field(default_factory=_now)
    metadata: dict[str, Any] = field(default_factory=dict)


AgentEvent = Union[
    StreamEvent,
    StatusEvent,
    ErrorEvent,
    ToolStarted,
    ToolProgress,
    ToolCompleted,
    PermissionRequested,
    PermissionResolved,
    TurnCompleted,
]
