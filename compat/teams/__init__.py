"""Legacy path for team types and coordination; the on-disk pieces come from storage."""

from bigcode.coding.teams import *  # noqa: F401,F403
from bigcode.coding.teams import TeamFiles, sanitize_team_name
from bigcode.connections.process.backend_detect import detect_backend, detect_pane_backend  # noqa: F401
from bigcode.connections.storage.teams import FileMailbox as Mailbox, unique_team_name  # noqa: F401
from .manager import TeamManager  # noqa: F401  (the legacy constructor)
from .shared_task import SharedTask, SharedTaskStore  # noqa: F401

__all__ = [
    "AgentTeam",
    "AgentNameRegistry",
    "BackendDetectionError",
    "BackendType",
    "Mailbox",
    "MailboxMessage",
    "SharedTask",
    "SharedTaskStore",
    "TeammateInfo",
    "TeammateProgress",
    "TeamError",
    "TeamManager",
    "create_message",
    "detect_backend",
    "get_coordinator_system_prompt",
    "get_coordinator_user_context",
    "resolve_team_dir",
    "resolve_team_root",
    "unique_team_name",
]
