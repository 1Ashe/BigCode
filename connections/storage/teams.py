from __future__ import annotations

import json
import logging
from pathlib import Path

from bigcode.coding.teams.mailbox import MailboxMessage
from bigcode.coding.teams.models import AgentTeam, BackendType, resolve_team_root, sanitize_team_name

log = logging.getLogger(__name__)


class FileMailbox:
    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir)

    def _agent_dir(self, agent_id: str) -> Path:
        return self._base_dir / agent_id

    def write(self, agent_id: str, message: MailboxMessage) -> None:
        d = self._agent_dir(agent_id)
        d.mkdir(parents=True, exist_ok=True)
        filename = f"{message.timestamp:.6f}_{message.id}.json"
        (d / filename).write_text(
            json.dumps(message.to_dict(), ensure_ascii=False),
            encoding="utf-8",
        )

    def read(self, agent_id: str) -> list[MailboxMessage]:
        d = self._agent_dir(agent_id)
        if not d.exists():
            return []
        messages: list[MailboxMessage] = []
        for f in sorted(d.iterdir()):
            if f.suffix != ".json":
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                messages.append(MailboxMessage.from_dict(data))
            except (json.JSONDecodeError, KeyError):
                continue
        return messages

    def consume(self, agent_id: str) -> list[MailboxMessage]:
        d = self._agent_dir(agent_id)
        if not d.exists():
            return []
        messages: list[MailboxMessage] = []
        for f in sorted(d.iterdir()):
            if f.suffix != ".json":
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                messages.append(MailboxMessage.from_dict(data))
                f.unlink()
            except (json.JSONDecodeError, KeyError):
                continue
        return messages

    def broadcast(
        self,
        team_members: list[str],
        message: MailboxMessage,
        exclude: str = "",
    ) -> None:
        for agent_id in team_members:
            if agent_id == exclude:
                continue
            self.write(agent_id, message)

    def cleanup(self, agent_id: str) -> None:
        d = self._agent_dir(agent_id)
        if d.exists():
            for f in d.iterdir():
                f.unlink(missing_ok=True)
            d.rmdir()

    def cleanup_all(self) -> None:
        if not self._base_dir.exists():
            return
        for d in self._base_dir.iterdir():
            if d.is_dir():
                for f in d.iterdir():
                    f.unlink(missing_ok=True)
                d.rmdir()


def unique_team_name(project_state_dir: Path, team_name: str) -> str:
    slug = sanitize_team_name(team_name)
    base_dir = resolve_team_root(project_state_dir)
    if not (base_dir / slug).exists():
        return slug
    counter = 2
    while (base_dir / f"{slug}-{counter}").exists():
        counter += 1
    return f"{slug}-{counter}"


class TeamFileStore:
    """Team directories under the project state directory."""

    def unique_name(self, project_state_dir: Path, name: str) -> str:
        return unique_team_name(project_state_dir, name)

    def create_team(self, team: AgentTeam) -> Path:
        team_dir = Path(team.config_path).parent
        team_dir.mkdir(parents=True, exist_ok=True)
        self.save_team(team)
        (team_dir / "mailbox").mkdir(parents=True, exist_ok=True)
        return team_dir

    def load_team(self, config_path: str) -> AgentTeam | None:
        try:
            data = json.loads(Path(config_path).read_text(encoding="utf-8"))
        except OSError:
            return None
        team = AgentTeam.from_dict(data)
        team.config_path = str(config_path)
        return team

    def save_team(self, team: AgentTeam) -> None:
        path = Path(team.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(team.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    def open_mailbox(self, mailbox_dir: Path) -> FileMailbox | None:
        return FileMailbox(mailbox_dir) if mailbox_dir.exists() else None

    def delete_team_dir(self, team_dir: Path) -> None:
        import shutil

        try:
            if team_dir.exists():
                shutil.rmtree(team_dir, ignore_errors=True)
        except Exception as exc:
            log.warning("Failed to remove directory %s: %s", team_dir, exc)

    def remove_worktree(self, worktree_path: str) -> None:
        import shutil
        import subprocess

        try:
            subprocess.run(["git", "worktree", "remove", worktree_path, "--force"], capture_output=True, timeout=10)
        except Exception as exc:
            log.warning("git worktree remove failed for %s: %s", worktree_path, exc)
            try:
                if Path(worktree_path).exists():
                    shutil.rmtree(worktree_path, ignore_errors=True)
            except Exception:
                pass

    def kill_pane(self, pane_id: str, backend_type: str) -> None:
        if backend_type != BackendType.TMUX.value:
            return
        from bigcode.connections.process.panes.tmux import kill_pane

        try:
            kill_pane(pane_id)
        except Exception as exc:
            log.warning("Failed to kill pane %s: %s", pane_id, exc)
