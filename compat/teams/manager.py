"""Legacy path for team coordination; without adapters it uses local files and backend detection."""
from bigcode.coding.teams.manager import *  # noqa: F401,F403
from bigcode.coding.teams.manager import TeamManager as _TeamManager


class TeamManager(_TeamManager):
    def __init__(self, project_state_dir, worktree_manager=None, trace_manager=None, *, task_store=None, files=None, detect_backend=None):
        if files is None:
            from bigcode.connections.storage.teams import TeamFileStore

            files = TeamFileStore()
        if detect_backend is None:
            from bigcode.connections.process.backend_detect import detect_backend as detect

            detect_backend = detect
        super().__init__(
            project_state_dir, worktree_manager=worktree_manager, trace_manager=trace_manager,
            task_store=task_store, files=files, detect_backend=detect_backend,
        )
