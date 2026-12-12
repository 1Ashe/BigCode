from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from bigcode.coding.teams.progress import TeammateProgress


class BackendType(str, Enum):
    TMUX = "tmux"
    ITERM2 = "iterm2"
    IN_PROCESS = "in-process"


@dataclass
class TeammateInfo:
    name: str
    agent_id: str
    agent_type: str
    model: str
    worktree_path: str
    backend_type: str
    is_active: bool | None = None
    progress: Any | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "model": self.model,
            "worktree_path": self.worktree_path,
            "backend_type": self.backend_type,
            "is_active": self.is_active,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TeammateInfo:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


def sanitize_team_name(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]", "-", name.strip().lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug or "team"


def resolve_team_root(project_state_dir: Path) -> Path:
    return project_state_dir / "teams"


def resolve_team_dir(project_state_dir: Path, team_name: str) -> Path:
    return resolve_team_root(project_state_dir) / sanitize_team_name(team_name)


@dataclass
class AgentTeam:
    name: str
    lead_agent_id: str
    members: list[TeammateInfo] = field(default_factory=list)
    config_path: str = ""
    description: str = ""

    def get_member(self, name_or_id: str) -> TeammateInfo | None:
        for m in self.members:
            if m.name == name_or_id or m.agent_id == name_or_id:
                return m
        return None

    def add_member(self, member: TeammateInfo) -> None:
        self.members.append(member)

    def remove_member(self, name_or_id: str) -> bool:
        for i, m in enumerate(self.members):
            if m.name == name_or_id or m.agent_id == name_or_id:
                self.members.pop(i)
                return True
        return False

    def set_member_active(self, name_or_id: str, is_active: bool | None) -> bool:
        member = self.get_member(name_or_id)
        if member is None:
            return False
        member.is_active = is_active
        return True

    def all_idle(self) -> bool:
        return all(m.is_active is False for m in self.members)

    def active_members(self) -> list[TeammateInfo]:
        return [m for m in self.members if m.is_active is not False]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "lead_agent_id": self.lead_agent_id,
            "members": [m.to_dict() for m in self.members],
            "config_path": self.config_path,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentTeam:
        members = [TeammateInfo.from_dict(m) for m in data.get("members", [])]
        return cls(
            name=data["name"],
            lead_agent_id=data["lead_agent_id"],
            members=members,
            config_path=data.get("config_path", ""),
            description=data.get("description", ""),
        )


class BackendDetectionError(Exception):
    """No terminal backend can host separate teammate panes."""
