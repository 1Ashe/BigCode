"""Legacy path for the default-wired session and the agent event contract."""

from bigcode.engine.events import (
    AgentEvent,
    ErrorEvent,
    PermissionRequested,
    PermissionResolved,
    StatusEvent,
    StreamEvent,
    ToolCompleted,
    ToolProgress,
    ToolStarted,
    TurnCompleted,
)
from bigcode.engine.gateway import EVENT_SCHEMA_VERSION, serialize_agent_event

__all__ = [
    "AgentEvent",
    "AgentSession",
    "EVENT_SCHEMA_VERSION",
    "ErrorEvent",
    "PermissionRequested",
    "PermissionResolved",
    "StatusEvent",
    "StreamEvent",
    "TurnCompleted",
    "ToolCompleted",
    "ToolProgress",
    "ToolStarted",
    "serialize_agent_event",
]


def __getattr__(name: str):
    if name == "AgentSession":
        from bigcode.bootstrap import AgentSession

        return AgentSession
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
