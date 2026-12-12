from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from bigcode.coding.agents.launch import AgentLaunchService
from bigcode.coding.agents import apply_coordinator_filter
from bigcode.coding.tasks import get_task_list_id
from bigcode.coding.teams import BackendDetectionError, TeamError
from bigcode.coding.tools.ports import ToolIdentity, ToolServices, WorkspaceChange
from bigcode.coding.worktree import validate_slug

if TYPE_CHECKING:
    from .session import AgentSession


def build_tool_services(
    session: AgentSession,
    *,
    capabilities: Callable[[], list[str]] = list,
    team_changed: Callable[[], None] | None = None,
) -> ToolServices:
    def identity() -> ToolIdentity:
        return ToolIdentity(
            task_list_id=get_task_list_id(session),
            team_name=session.team_name,
            team_role=session.team_role,
            teammate_name=session.teammate_name,
            session_id=session.session_id,
        )

    def load_skill(name: str, prompt_body: str) -> list[str]:
        session.record_loaded_skill(name)
        session.activate_skill(name, prompt_body)
        return session.register_skill_directory_tools(name)

    return ToolServices(
        identity=identity,
        agents=AgentLaunchService(session, capabilities),
        teams=TeamService(session, team_changed),
        worktrees=WorktreeService(session) if session.worktree_manager is not None else None,
        load_skill=load_skill,
        record_loaded_skill=session.record_loaded_skill,
        record_last_verification=session.record_last_verification,
        open_tasks=session.services.task_store,
        panes=session.services.panes,
    )


class TeamService:
    def __init__(self, session: AgentSession, team_changed: Callable[[], None] | None):
        self._session = session
        self._team_changed = team_changed

    def create(self, name: str, description: str) -> dict[str, object]:
        session = self._session
        mode = getattr(session.config, "teammate_mode", "")
        interactive = not session.non_interactive
        try:
            backend = session.team_manager.detect_backend(mode, interactive)
        except BackendDetectionError as exc:
            raise RuntimeError(str(exc)) from exc
        try:
            team = session.team_manager.create_team(
                name=name,
                lead_agent_id=session.session_id,
                description=description,
                teammate_mode=mode,
                is_interactive=interactive,
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to create team: {exc}") from exc

        session.team_name = session.task_list_id = team.name
        session.team_role = "lead"
        tasks = session.services.task_store(session.config.project_state_dir)
        tasks.ensure_tasks_dir(team.name)
        tasks.reset_task_list(team.name)
        if self._team_changed is not None:
            self._team_changed()
        if getattr(session.config, "coordinator_mode", False):
            session.registry = apply_coordinator_filter(session.registry)
            session.runner.registry = session.registry
            session.coordinator_mode = True
        return {
            "team_name": team.name,
            "task_list_id": session.task_list_id,
            "backend": backend.value,
            "config_path": str(team.config_path),
        }

    def delete(self, name: str) -> dict[str, object]:
        session = self._session
        try:
            session.team_manager.delete_team(name)
        except TeamError as exc:
            raise RuntimeError(str(exc)) from exc
        except Exception as exc:
            raise RuntimeError(f"Failed to delete team: {exc}") from exc
        if session.team_name == name:
            session.team_name = session.teammate_name = session.team_role = None
            if self._team_changed is not None:
                self._team_changed()
        return {"deleted": True, "team_name": name}


class WorktreeService:
    def __init__(self, session: AgentSession):
        self._session = session

    def _switch(self, cwd: str, *, entering: bool, data: dict[str, object]) -> WorkspaceChange:
        self._session.set_effective_cwd(Path(cwd), include_workspace_root=entering)
        # Reuse the session's root and sandbox policy for tools already queued in this batch.
        current = self._session.make_tool_context()
        return WorkspaceChange(data, current.cwd, tuple(current.workspace_roots), current.sandbox_config)

    async def enter(self, name: str) -> WorkspaceChange:
        session = self._session
        manager = session.worktree_manager
        if manager.get_current_session() is not None:
            raise RuntimeError("Already in a worktree session")
        error = validate_slug(name)
        if error:
            raise RuntimeError(f"Invalid worktree name: {error}")
        try:
            wt = await manager.create(name)
            active = await manager.enter(name, original_cwd=session.effective_cwd, session_id=session.session_id)
        except Exception as exc:
            raise RuntimeError(f"Error creating worktree: {exc}") from exc
        return self._switch(
            active.worktree_path,
            entering=True,
            data={"worktree_path": str(active.worktree_path), "branch": wt.branch, "name": name},
        )

    async def exit(self, action: str, discard_changes: bool) -> WorkspaceChange:
        manager = self._session.worktree_manager
        active = manager.get_current_session()
        if active is None:
            raise RuntimeError(
                "No-op: there is no active EnterWorktree session to exit. "
                "This tool only operates on worktrees created by EnterWorktree "
                "in the current session — it will not touch worktrees created "
                "manually or in a previous session. No filesystem changes were made."
            )
        if action == "remove" and not discard_changes:
            changes = self._session.services.worktree_changes(active.worktree_path, active.original_head_commit)
            parts = []
            if changes.uncommitted > 0:
                word = "file" if changes.uncommitted == 1 else "files"
                parts.append(f"{changes.uncommitted} uncommitted {word}")
            if changes.new_commits > 0:
                word = "commit" if changes.new_commits == 1 else "commits"
                parts.append(f"{changes.new_commits} {word}")
            if parts:
                raise RuntimeError(
                    f"Worktree has {' and '.join(parts)}. "
                    "Removing will discard this work permanently. "
                    "Confirm with the user, then re-invoke with "
                    'discard_changes: true — or use action: "keep" '
                    "to preserve the worktree."
                )
        try:
            await manager.exit(active.worktree_name, action=action, discard_changes=discard_changes)
        except Exception as exc:
            raise RuntimeError(f"Error exiting worktree: {exc}") from exc
        return self._switch(
            active.original_cwd,
            entering=False,
            data={
                "worktree_path": str(active.worktree_path),
                "original_cwd": str(active.original_cwd),
                "preserved" if action == "keep" else "removed": True,
            },
        )
