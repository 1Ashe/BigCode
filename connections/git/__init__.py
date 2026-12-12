"""Git worktrees: creating, inspecting, entering and cleaning up isolated checkouts."""
from bigcode.coding.worktree import (
    Worktree,
    WorktreeError,
    WorktreeSession,
    build_worktree_notice,
    flatten_slug,
    generate_worktree_name,
    validate_slug,
)
from bigcode.connections.git.changes import (
    Changes,
    CleanupResult,
    count_worktree_changes,
    has_worktree_changes,
)
from bigcode.connections.git.cleanup import cleanup_stale_worktrees, start_stale_cleanup_task
from bigcode.connections.git.manager import WorktreeManager
from bigcode.connections.git.session import load_worktree_session, save_worktree_session

__all__ = [
    "Changes",
    "CleanupResult",
    "Worktree",
    "WorktreeError",
    "WorktreeManager",
    "WorktreeSession",
    "build_worktree_notice",
    "cleanup_stale_worktrees",
    "count_worktree_changes",
    "flatten_slug",
    "generate_worktree_name",
    "has_worktree_changes",
    "load_worktree_session",
    "save_worktree_session",
    "start_stale_cleanup_task",
    "validate_slug",
]
