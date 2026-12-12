"""Legacy path for agent definitions; parsing and loading read the local disk unless given a reader."""
from bigcode.coding.agents import *  # noqa: F401,F403
from bigcode.coding.agents import (  # noqa: F401
    COORDINATOR_MODE_ALLOWED_TOOLS,
    AgentDef,
    AgentParseError,
    BackgroundTask,
    ForkError,
    RunningSubagent,
    TaskManager,
    TraceManager,
    TraceNode,
    apply_coordinator_filter,
    build_forked_messages,
    build_teammate_tools,
    format_task_notification,
    resolve_agent_tools,
)
from .loader import AgentLoader  # noqa: F401
from .parser import parse_agent_file, parse_frontmatter  # noqa: F401

__all__ = [
    "AgentDef",
    "AgentLoader",
    "AgentParseError",
    "BackgroundTask",
    "RunningSubagent",
    "COORDINATOR_MODE_ALLOWED_TOOLS",
    "ForkError",
    "TaskManager",
    "TraceManager",
    "TraceNode",
    "apply_coordinator_filter",
    "build_forked_messages",
    "build_teammate_tools",
    "format_task_notification",
    "parse_agent_file",
    "parse_frontmatter",
    "resolve_agent_tools",
]
