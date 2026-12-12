"""Shared task lists: the task model, claim rules and the storage the coding layer needs."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol

from bigcode.engine.jsonutil import to_jsonable

VALID_TASK_STATUSES = {"pending", "in_progress", "completed"}

CLAIM_CLAIMED = "claimed"
CLAIM_NOT_FOUND = "not_found"
CLAIM_ALREADY_CLAIMED = "already_claimed"
CLAIM_ALREADY_RESOLVED = "already_resolved"
CLAIM_BLOCKED = "blocked"
CLAIM_AGENT_BUSY = "agent_busy"

TASK_LIST_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass
class Task:
    id: str
    subject: str
    description: str = ""
    active_form: str = ""
    owner: str | None = None
    status: str = "pending"
    blocks: list[str] = field(default_factory=list)
    blocked_by: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.id = str(self.id)
        self.subject = str(self.subject).strip()
        self.description = str(self.description or "")
        self.active_form = str(self.active_form or self.subject)
        self.owner = blank_to_none(self.owner)
        if self.status not in VALID_TASK_STATUSES:
            self.status = "pending"
        self.blocks = string_list(self.blocks)
        self.blocked_by = string_list(self.blocked_by)
        self.metadata = dict(self.metadata or {}) if isinstance(self.metadata, dict) else {}

    @property
    def title(self) -> str:
        return self.subject

    @property
    def assignee(self) -> str:
        return self.owner or ""

    def to_dict(self, *, include_compat: bool = True) -> dict[str, Any]:
        data = asdict(self)
        if include_compat:
            data["title"] = self.subject
            data["assignee"] = self.owner or ""
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Task":
        subject = data.get("subject")
        if subject is None:
            subject = data.get("title", "")
        owner = data.get("owner")
        if owner is None:
            owner = data.get("assignee")
        status = str(data.get("status") or "pending")
        if status == "blocked":
            status = "pending"
        metadata = data.get("metadata")
        return cls(
            id=str(data.get("id") or ""),
            subject=str(subject or ""),
            description=str(data.get("description") or ""),
            active_form=str(data.get("active_form") or subject or ""),
            owner=blank_to_none(owner),
            status=status,
            blocks=string_list(data.get("blocks")),
            blocked_by=string_list(data.get("blocked_by")),
            metadata=dict(metadata) if isinstance(metadata, dict) else {},
        )


@dataclass(frozen=True)
class TaskClaimResult:
    claimed: bool
    reason: str
    task: Task | None = None
    blocked_by: list[str] = field(default_factory=list)
    owner: str | None = None


def get_task_list_id(session: Any) -> str:
    value = getattr(session, "task_list_id", None)
    if value:
        return str(value)
    env_task_list_id = os.environ.get("BIGCODE_TASK_LIST_ID", "").strip()
    if env_task_list_id:
        return env_task_list_id
    config = getattr(session, "config", None)
    value = getattr(config, "task_default_list_id", None)
    if value:
        return str(value)
    return str(getattr(session, "session_id", "default") or "default")


def sanitize_task_list_id(task_list_id: str) -> str:
    value = TASK_LIST_ID_RE.sub("-", str(task_list_id or "").strip()).strip("-")
    if value in {"", ".", ".."}:
        return "default"
    return value[:128]


def unresolved_blockers(task: Task, tasks: Mapping[str, Task]) -> list[str]:
    return [
        blocker_id
        for blocker_id in task.blocked_by
        if (blocker := tasks.get(blocker_id)) is not None and blocker.status != "completed"
    ]


def task_to_public_dict(task: Task, tasks: Mapping[str, Task] | None = None) -> dict[str, Any]:
    data = task.to_dict()
    if tasks is not None:
        data["unresolved_blocked_by"] = unresolved_blockers(task, tasks)
    return data


def task_list_dir(project_state_dir: Path, task_list_id: str) -> Path:
    return project_state_dir / "tasks" / sanitize_task_list_id(task_list_id)


def task_path(tasks_dir: Path, task_id: str) -> Path:
    normalized = str(task_id or "").strip()
    if not normalized or not TASK_ID_RE.match(normalized):
        raise ValueError(f"invalid task id: {task_id!r}")
    return tasks_dir / f"{normalized}.json"


def to_mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump(exclude_unset=True)
    if hasattr(value, "__dict__"):
        return {k: v for k, v in vars(value).items() if not k.startswith("_")}
    return {}


def fields_set(value: Any) -> set[str]:
    fields = getattr(value, "model_fields_set", None)
    if fields is None:
        fields = getattr(value, "__fields_set__", None)
    return {str(item) for item in fields or set()}


def has_any(raw: Mapping[str, Any], source: Any, *names: str) -> bool:
    if any(name in raw for name in names):
        return True
    fields = fields_set(source)
    return any(name in fields for name in names)


def first_present(raw: Mapping[str, Any], source: Any, *names: str) -> Any:
    for name in names:
        if name in raw:
            return raw[name]
    for name in names:
        if has_any(raw, source, name):
            return getattr(source, name, None)
    return None


def blank_to_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, list | tuple | set):
        raw_items = list(value)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def dict_or_empty(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return dict(to_jsonable(value))


def append_unique(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)


def task_sort_key(task_id: str) -> tuple[int, int | str]:
    return (0, int(task_id)) if str(task_id).isdigit() else (1, str(task_id))


class TaskStorage(Protocol):
    """A project's task lists; the file-backed implementation is supplied by the session."""

    def ensure_tasks_dir(self, task_list_id: str) -> Path: ...
    def reset_task_list(self, task_list_id: str) -> None: ...
    def create_task(self, task_list_id: str, data: Any) -> Task: ...
    def get_task(self, task_list_id: str, task_id: str) -> Task | None: ...
    def list_tasks(self, task_list_id: str, status: str | None = None, owner: str | None = None) -> list[Task]: ...
    def update_task(self, task_list_id: str, task_id: str, updates: Any) -> Task | None: ...
    def delete_task(self, task_list_id: str, task_id: str) -> bool: ...
    def block_task(self, task_list_id: str, from_task_id: str, to_task_id: str) -> tuple[Task, Task]: ...
    def claim_task(self, task_list_id: str, task_id: str, claimant: str, check_agent_busy: bool = False) -> TaskClaimResult: ...
    def unassign_owner_tasks(self, task_list_id: str, owner_names: list[str], reason: str = "") -> list[Task]: ...


__all__ = [
    "CLAIM_AGENT_BUSY", "CLAIM_ALREADY_CLAIMED", "CLAIM_ALREADY_RESOLVED", "CLAIM_BLOCKED", "CLAIM_CLAIMED",
    "CLAIM_NOT_FOUND", "TASK_ID_RE", "TASK_LIST_ID_RE", "VALID_TASK_STATUSES", "Task", "TaskClaimResult",
    "TaskStorage", "append_unique", "blank_to_none", "dict_or_empty", "fields_set", "first_present",
    "get_task_list_id", "has_any", "sanitize_task_list_id", "string_list", "task_list_dir", "task_path",
    "task_sort_key", "task_to_public_dict", "to_mapping", "unresolved_blockers",
]
