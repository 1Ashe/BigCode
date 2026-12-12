"""Legacy path for ``bigcode.connections.git``: its names, with submodules resolved through this package."""

from bigcode.connections.git import *  # noqa: F401,F403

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
