"""Coding-agent policy: context, tools, agents and teams.

The session in ``bigcode.coding.session`` takes every external dependency
explicitly; ``bigcode.bootstrap.AgentSession`` is the entry with local defaults.
"""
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
    "EVENT_SCHEMA_VERSION",
    "ErrorEvent",
    "PermissionRequested",
    "PermissionResolved",
    "StatusEvent",
    "StreamEvent",
    "ToolCompleted",
    "ToolProgress",
    "ToolStarted",
    "TurnCompleted",
    "serialize_agent_event",
]
