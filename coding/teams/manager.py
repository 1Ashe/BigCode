from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from bigcode.coding.teams.files import TeamFiles
from bigcode.coding.teams.mailbox import Mailbox, create_message
from bigcode.coding.teams.models import (
    AgentTeam,
    BackendType,
    TeammateInfo,
    resolve_team_dir,
)
from bigcode.coding.teams.progress import TeammateProgress
from bigcode.coding.teams.registry import AgentNameRegistry
from bigcode.coding.tasks import TaskStorage

if TYPE_CHECKING:
    from bigcode.coding.session import AgentSession
    from bigcode.coding.teams.spawn_inprocess import InProcessTeammateHandle

log = logging.getLogger(__name__)


class TeamError(Exception):
    pass


class TeamManager:
    def __init__(
        self,
        project_state_dir: Path,
        worktree_manager: Any = None,
        trace_manager: Any = None,
        *,
        task_store: Callable[[Path], TaskStorage] | None = None,
        files: TeamFiles,
        detect_backend: Callable[[str, bool], "BackendType"],
    ) -> None:
        self.task_store = task_store
        self._files = files
        self._detect_backend = detect_backend
        self.project_state_dir = project_state_dir
        self._teams: dict[str, AgentTeam] = {}
        self._mailboxes: dict[str, Mailbox] = {}
        self._inprocess_handles: dict[str, InProcessTeammateHandle] = {}
        self._pane_ids: dict[str, str] = {}
        self._detected_backend: BackendType | None = None
        self._worktree_manager = worktree_manager
        self._trace_manager = trace_manager
        self._teammate_team_map: dict[str, str] = {}

    def detect_backend(
        self,
        teammate_mode: str = "",
        is_interactive: bool = True,
    ) -> BackendType:
        if self._detected_backend is None:
            self._detected_backend = self._detect_backend(teammate_mode, is_interactive)
        return self._detected_backend

    def create_team(
        self,
        name: str,
        lead_agent_id: str,
        description: str = "",
        teammate_mode: str = "",
        is_interactive: bool = True,
    ) -> AgentTeam:
        backend = self.detect_backend(teammate_mode, is_interactive)
        slug = self._files.unique_name(self.project_state_dir, name)
        team_dir = resolve_team_dir(self.project_state_dir, slug)

        team = AgentTeam(
            name=slug,
            lead_agent_id=lead_agent_id,
            config_path=str(team_dir / "config.json"),
            description=description,
        )
        team_dir = self._files.create_team(team)
        mailbox = self._files.open_mailbox(team_dir / "mailbox")

        self._teams[slug] = team
        self._mailboxes[slug] = mailbox

        log.info("Created team '%s' at %s (backend=%s)", slug, team_dir, backend.value)
        return team

    def _tasks(self) -> TaskStorage:
        if self.task_store is None:
            raise RuntimeError("Task storage is not available.")
        return self.task_store(self.project_state_dir)

    def get_team(self, name: str) -> AgentTeam | None:
        if name in self._teams:
            return self._teams[name]
        team_dir = resolve_team_dir(self.project_state_dir, name)
        config_path = team_dir / "config.json"
        team = self._files.load_team(str(config_path))
        if team is not None:
            self._teams[name] = team
        return team

    def team_dir(self, team_name: str) -> Path:
        return resolve_team_dir(self.project_state_dir, team_name)

    def get_mailbox(self, team_name: str) -> Mailbox | None:
        if team_name in self._mailboxes:
            return self._mailboxes[team_name]
        team_dir = resolve_team_dir(self.project_state_dir, team_name)
        mailbox_dir = team_dir / "mailbox"
        mailbox = self._files.open_mailbox(mailbox_dir)
        if mailbox is not None:
            self._mailboxes[team_name] = mailbox
        return mailbox

    def register_member(
        self,
        team_name: str,
        member: TeammateInfo,
    ) -> None:
        team = self.get_team(team_name)
        if team is None:
            raise TeamError(f"Team '{team_name}' not found")
        team.add_member(member)
        self.save_team(team)

        AgentNameRegistry.instance().register(member.name, member.agent_id)
        self._teammate_team_map[member.agent_id] = team_name
        log.info("Registered member '%s' (agent=%s) in team '%s'", member.name, member.agent_id, team_name)

    def save_team(self, team: AgentTeam) -> None:
        self._files.save_team(team)

    def set_member_active(self, team_name: str, member_name: str, is_active: bool) -> None:
        team = self.get_team(team_name)
        if team is None:
            return
        team.set_member_active(member_name, is_active)
        self.save_team(team)

    def mark_member_active(self, team_name: str, member_name: str) -> None:
        self.set_member_active(team_name, member_name, True)

    def set_member_idle(self, team_name: str, member_name: str) -> None:
        self.set_member_active(team_name, member_name, False)

        team = self.get_team(team_name)
        if team is None:
            return
        mailbox = self.get_mailbox(team_name)
        if mailbox:
            msg = create_message(
                from_agent=member_name,
                to_agent=team.lead_agent_id,
                content=f"Teammate '{member_name}' is now idle (run_to_completion finished).",
                summary=f"{member_name} idle",
                message_type="text",
            )
            mailbox.write(team.lead_agent_id, msg)

    def register_inprocess_handle(self, agent_id: str, handle: InProcessTeammateHandle) -> None:
        self._inprocess_handles[agent_id] = handle

    async def close(self) -> None:
        current = asyncio.current_task()
        tasks = {handle.task for handle in self._inprocess_handles.values() if handle.task is not current}
        self._inprocess_handles.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def register_pane_id(self, agent_id: str, pane_id: str) -> None:
        self._pane_ids[agent_id] = pane_id

    def get_pane_id(self, agent_id: str) -> str | None:
        return self._pane_ids.get(agent_id)

    def delete_team(self, team_name: str) -> None:
        team = self.get_team(team_name)
        if team is None:
            raise TeamError(f"Team '{team_name}' not found")

        active = [m for m in team.members if m.is_active is not False]
        if active:
            names = ", ".join(m.name for m in active)
            raise TeamError(f"Cannot delete team: active members: {names}")

        self._tasks().unassign_owner_tasks(
            team.name,
            [member.name for member in team.members],
            "team deleted",
        )

        for member in list(team.members):
            AgentNameRegistry.instance().unregister(member.name)

            handle = self._inprocess_handles.pop(member.agent_id, None)
            if handle and not handle.done:
                handle.cancel()

            pane_id = self._pane_ids.pop(member.agent_id, None)
            if pane_id:
                self._files.kill_pane(pane_id, member.backend_type)

            if member.worktree_path:
                self._files.remove_worktree(member.worktree_path)

            if self._trace_manager:
                self._trace_manager.remove(member.agent_id)

        mailbox = self.get_mailbox(team_name)
        if mailbox:
            mailbox.cleanup_all()

        team_dir = resolve_team_dir(self.project_state_dir, team_name)
        self._files.delete_team_dir(team_dir)

        self._teams.pop(team_name, None)
        self._mailboxes.pop(team_name, None)

        log.info("Deleted team '%s'", team_name)

    def get_team_for_teammate(self, agent_id: str) -> str | None:
        if agent_id in self._teammate_team_map:
            return self._teammate_team_map[agent_id]
        for name, team in self._teams.items():
            for m in team.members:
                if m.agent_id == agent_id:
                    return name
        return None

    def drain_lead_mailbox(self) -> list[str]:
        notes: list[str] = []
        for team_name in list(self._teams.keys()):
            team = self.get_team(team_name)
            if team is None:
                continue
            mailbox = self.get_mailbox(team_name)
            if mailbox is None:
                continue
            msgs = mailbox.consume(team.lead_agent_id)
            if not msgs:
                continue
            parts = [f'<team-notification team="{team_name}">']
            for m in msgs:
                parts.append(f"from={m.from_agent}: {m.content}")
            parts.append("</team-notification>")
            notes.append("\n".join(parts))
        return notes

    def get_all_teammate_progress(self) -> list[TeammateProgress]:
        results: list[TeammateProgress] = []
        for team in self._teams.values():
            for member in team.members:
                if hasattr(member, "progress") and member.progress is not None:
                    results.append(member.progress)
        return results

    def on_teammate_completed(self, agent_id: str) -> None:
        team_name = self.get_team_for_teammate(agent_id)
        if team_name is None:
            return
        team = self.get_team(team_name)
        if team is None:
            return
        member = next((m for m in team.members if m.agent_id == agent_id), None)
        if member:
            self.set_member_idle(team_name, member.name)
