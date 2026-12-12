from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any



SNAPSHOT_VERSION = 2
DEFAULT_MAX_SESSION_AGE_DAYS = 30
SESSION_COUNTER_FILE = "session_counter"


@dataclass
class SessionSnapshot:
    session_id: str
    cwd: str
    repo_root: str
    model: str | None
    permission_mode: str
    task_list_id: str
    transcript_path: str
    message_count: int
    read_file_snapshots: list[dict[str, Any]] = field(default_factory=list)
    loaded_skills: list[str] = field(default_factory=list)
    active_skills: dict[str, str] = field(default_factory=dict)
    last_verification: dict[str, Any] | None = None
    system_prompt: str | None = None
    compact_auto_failures: int = 0
    compact_turn_index: int = 0
    tool_budget_seen_ids: list[str] = field(default_factory=list)
    tool_budget_replacements: dict[str, str] = field(default_factory=dict)
    team_name: str | None = None
    teammate_name: str | None = None
    team_role: str | None = None
    plan_state: dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)
    version: int = SNAPSHOT_VERSION


@dataclass(frozen=True)
class SessionListItem:
    session_id: str
    cwd: str
    model: str | None
    message_count: int
    updated_at: float
    transcript_path: str
    snapshot_path: str | None = None


def session_snapshot_path(project_state_dir: Path, session_id: str) -> Path:
    return project_state_dir / "sessions" / f"{session_id}.json"


def snapshot_from_dict(data: dict[str, Any]) -> SessionSnapshot | None:
    try:
        session_id = str(data["session_id"])
    except Exception:
        return None

    read_file_snapshots = data.get("read_file_snapshots") or []
    if not isinstance(read_file_snapshots, list):
        read_file_snapshots = []
    loaded_skills = data.get("loaded_skills") or []
    if not isinstance(loaded_skills, list):
        loaded_skills = []
    active_skills = data.get("active_skills") or {}
    if not isinstance(active_skills, dict):
        active_skills = {}
    last_verification = data.get("last_verification")
    if not isinstance(last_verification, dict):
        last_verification = None
    plan_state = data.get("plan_state") or {}
    if not isinstance(plan_state, dict):
        plan_state = {}
    return SessionSnapshot(
        session_id=session_id,
        cwd=str(data.get("cwd") or ""),
        repo_root=str(data.get("repo_root") or ""),
        model=str(data["model"]) if data.get("model") else None,
        permission_mode=str(data.get("permission_mode") or "default"),
        task_list_id=str(data.get("task_list_id") or session_id),
        transcript_path=str(data.get("transcript_path") or ""),
        message_count=_int_or_zero(data.get("message_count")),
        read_file_snapshots=[item for item in read_file_snapshots if isinstance(item, dict)],
        loaded_skills=[str(item) for item in loaded_skills if isinstance(item, str)],
        active_skills={str(k): str(v) for k, v in active_skills.items() if isinstance(k, str) and isinstance(v, str)},
        last_verification=last_verification,
        system_prompt=str(data["system_prompt"]) if data.get("system_prompt") else None,
        compact_auto_failures=_int_or_zero(data.get("compact_auto_failures")),
        compact_turn_index=_int_or_zero(data.get("compact_turn_index")),
        tool_budget_seen_ids=[
            str(item) for item in (data.get("tool_budget_seen_ids") or [])
        ],
        tool_budget_replacements={
            str(k): str(v) for k, v in (data.get("tool_budget_replacements") or {}).items()
        },
        team_name=str(data["team_name"]) if data.get("team_name") else None,
        teammate_name=str(data["teammate_name"]) if data.get("teammate_name") else None,
        team_role=str(data["team_role"]) if data.get("team_role") else None,
        plan_state=dict(plan_state),
        updated_at=float(data.get("updated_at") or 0.0),
        version=_int_or_zero(data.get("version")) or SNAPSHOT_VERSION,
    )


def _int_or_zero(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
