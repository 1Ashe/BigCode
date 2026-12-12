"""File-backed task lists shared between processes through an exclusive lock per list."""
from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from bigcode.coding.tasks import (
    CLAIM_AGENT_BUSY,
    CLAIM_ALREADY_CLAIMED,
    CLAIM_ALREADY_RESOLVED,
    CLAIM_BLOCKED,
    CLAIM_CLAIMED,
    CLAIM_NOT_FOUND,
    Task,
    TaskClaimResult,
    VALID_TASK_STATUSES,
    append_unique,
    blank_to_none,
    dict_or_empty,
    first_present,
    has_any,
    string_list,
    task_list_dir,
    task_path,
    task_sort_key,
    to_mapping,
)
from bigcode.connections.storage.jsonio import write_json_file
from bigcode.engine.jsonutil import to_jsonable


class TaskStore:
    def __init__(self, project_state_dir: str | Path) -> None:
        self.project_state_dir = Path(project_state_dir)

    def ensure_tasks_dir(self, task_list_id: str) -> Path:
        path = task_list_dir(self.project_state_dir, task_list_id)
        path.mkdir(parents=True, exist_ok=True)
        for filename in (".lock", ".highwatermark"):
            target = path / filename
            if not target.exists():
                try:
                    target.touch()
                except OSError:
                    pass
        return path

    def reset_task_list(self, task_list_id: str) -> None:
        with self._locked(task_list_id) as tasks_dir:
            highwater = self._read_highwatermark(tasks_dir)
            for task_path in tasks_dir.glob("*.json"):
                _safe_unlink(task_path)
            self._write_highwatermark(tasks_dir, highwater)

    def create_task(self, task_list_id: str, data: Any) -> Task:
        raw = to_mapping(data)
        subject = first_present(raw, data, "subject", "title")
        if not str(subject or "").strip():
            raise ValueError("subject must not be empty")
        with self._locked(task_list_id) as tasks_dir:
            task_id = str(self._read_highwatermark(tasks_dir) + 1)
            owner = first_present(raw, data, "owner", "assignee")
            task = Task(
                id=task_id,
                subject=str(subject).strip(),
                description=str(first_present(raw, data, "description") or ""),
                active_form=str(first_present(raw, data, "active_form") or subject),
                owner=blank_to_none(owner),
                status="pending",
                blocks=string_list(first_present(raw, data, "blocks")),
                blocked_by=string_list(first_present(raw, data, "blocked_by")),
                metadata=dict_or_empty(first_present(raw, data, "metadata")),
            )
            self._write_task(tasks_dir, task)
            self._write_highwatermark(tasks_dir, int(task_id))
            return task

    def get_task(self, task_list_id: str, task_id: str) -> Task | None:
        with self._locked(task_list_id) as tasks_dir:
            return self._read_task(tasks_dir, task_id)

    def list_tasks(
        self,
        task_list_id: str,
        *,
        status: str | None = None,
        owner: str | None = None,
    ) -> list[Task]:
        with self._locked(task_list_id) as tasks_dir:
            tasks = self._read_all_tasks(tasks_dir)
        if status:
            tasks = [task for task in tasks if task.status == status]
        if owner is not None:
            owner_value = blank_to_none(owner)
            tasks = [task for task in tasks if task.owner == owner_value]
        return tasks

    def update_task(self, task_list_id: str, task_id: str, updates: Any) -> Task | None:
        raw = to_mapping(updates)
        with self._locked(task_list_id) as tasks_dir:
            task = self._read_task(tasks_dir, task_id)
            if task is None:
                return None

            subject = first_present(raw, updates, "subject", "title")
            if subject is not None:
                task.subject = str(subject).strip()
                if not task.subject:
                    raise ValueError("subject must not be empty")

            if has_any(raw, updates, "description"):
                task.description = str(first_present(raw, updates, "description") or "")
            if has_any(raw, updates, "active_form"):
                task.active_form = str(first_present(raw, updates, "active_form") or task.subject)

            if has_any(raw, updates, "owner", "assignee"):
                task.owner = blank_to_none(first_present(raw, updates, "owner", "assignee"))

            status = first_present(raw, updates, "status")
            if status is not None:
                status = str(status)
                if status == "deleted":
                    self._delete_task_locked(tasks_dir, task_id)
                    return task
                if status not in VALID_TASK_STATUSES:
                    raise ValueError(f"status must be one of: {', '.join(sorted(VALID_TASK_STATUSES))}")
                task.status = status

            if has_any(raw, updates, "metadata"):
                metadata_updates = dict_or_empty(first_present(raw, updates, "metadata"))
                for key, value in metadata_updates.items():
                    if value is None:
                        task.metadata.pop(key, None)
                    else:
                        task.metadata[key] = value

            if has_any(raw, updates, "blocks"):
                task.blocks = string_list(first_present(raw, updates, "blocks"))
            if has_any(raw, updates, "blocked_by"):
                task.blocked_by = string_list(first_present(raw, updates, "blocked_by"))

            add_blocks = string_list(first_present(raw, updates, "add_blocks", "addBlocks"))
            add_blocked_by = string_list(first_present(raw, updates, "add_blocked_by", "addBlockedBy"))

            related_updates: dict[str, Task] = {}
            for target_id in add_blocks:
                append_unique(task.blocks, target_id)
                target = related_updates.get(target_id) or self._read_task(tasks_dir, target_id)
                if target is not None:
                    append_unique(target.blocked_by, task.id)
                    related_updates[target.id] = target

            for blocker_id in add_blocked_by:
                append_unique(task.blocked_by, blocker_id)
                blocker = related_updates.get(blocker_id) or self._read_task(tasks_dir, blocker_id)
                if blocker is not None:
                    append_unique(blocker.blocks, task.id)
                    related_updates[blocker.id] = blocker

            self._write_task(tasks_dir, task)
            for related in related_updates.values():
                if related.id != task.id:
                    self._write_task(tasks_dir, related)
            return task

    def delete_task(self, task_list_id: str, task_id: str) -> bool:
        with self._locked(task_list_id) as tasks_dir:
            task = self._read_task(tasks_dir, task_id)
            if task is None:
                return False
            return self._delete_task_locked(tasks_dir, task_id)

    def _delete_task_locked(self, tasks_dir: Path, task_id: str) -> bool:
        highwater = self._read_highwatermark(tasks_dir)
        try:
            path = task_path(tasks_dir, task_id)
        except ValueError:
            return False
        if not path.exists():
            return False

        _safe_unlink(path)
        for related in self._read_all_tasks(tasks_dir):
            changed = False
            if task_id in related.blocks:
                related.blocks = [value for value in related.blocks if value != task_id]
                changed = True
            if task_id in related.blocked_by:
                related.blocked_by = [value for value in related.blocked_by if value != task_id]
                changed = True
            if changed:
                self._write_task(tasks_dir, related)
        self._write_highwatermark(tasks_dir, highwater)
        return True

    def block_task(self, task_list_id: str, from_task_id: str, to_task_id: str) -> tuple[Task, Task]:
        with self._locked(task_list_id) as tasks_dir:
            source = self._read_task(tasks_dir, from_task_id)
            target = self._read_task(tasks_dir, to_task_id)
            if source is None:
                raise KeyError(f"Task '{from_task_id}' not found")
            if target is None:
                raise KeyError(f"Task '{to_task_id}' not found")
            append_unique(source.blocks, target.id)
            append_unique(target.blocked_by, source.id)
            self._write_task(tasks_dir, source)
            self._write_task(tasks_dir, target)
            return source, target

    def claim_task(
        self,
        task_list_id: str,
        task_id: str,
        claimant: str,
        *,
        check_agent_busy: bool = False,
    ) -> TaskClaimResult:
        claimant = str(claimant or "").strip()
        if not claimant:
            raise ValueError("claimant must not be empty")
        with self._locked(task_list_id) as tasks_dir:
            task = self._read_task(tasks_dir, task_id)
            if task is None:
                return TaskClaimResult(False, CLAIM_NOT_FOUND)
            if task.status == "completed":
                return TaskClaimResult(False, CLAIM_ALREADY_RESOLVED, task=task)
            if task.owner and task.owner != claimant:
                return TaskClaimResult(False, CLAIM_ALREADY_CLAIMED, task=task, owner=task.owner)

            all_tasks = {item.id: item for item in self._read_all_tasks(tasks_dir)}
            unresolved = [
                blocker_id
                for blocker_id in task.blocked_by
                if (blocker := all_tasks.get(blocker_id)) is not None and blocker.status != "completed"
            ]
            if unresolved:
                return TaskClaimResult(False, CLAIM_BLOCKED, task=task, blocked_by=unresolved)

            if check_agent_busy:
                busy = next(
                    (
                        item
                        for item in all_tasks.values()
                        if item.id != task.id and item.owner == claimant and item.status != "completed"
                    ),
                    None,
                )
                if busy is not None:
                    return TaskClaimResult(False, CLAIM_AGENT_BUSY, task=task, owner=claimant)

            task.owner = claimant
            self._write_task(tasks_dir, task)
            return TaskClaimResult(True, CLAIM_CLAIMED, task=task, owner=claimant)

    def unassign_owner_tasks(self, task_list_id: str, owner_names: list[str], reason: str = "") -> list[Task]:
        owners = {blank_to_none(owner) for owner in owner_names}
        owners.discard(None)
        if not owners:
            return []
        changed: list[Task] = []
        with self._locked(task_list_id) as tasks_dir:
            for task in self._read_all_tasks(tasks_dir):
                if task.owner not in owners or task.status == "completed":
                    continue
                task.owner = None
                task.status = "pending"
                if reason:
                    task.metadata = {**task.metadata, "unassigned_reason": reason}
                self._write_task(tasks_dir, task)
                changed.append(task)
        return changed

    def create(self, task_list_id: str, data: Any) -> str:
        return self.create_task(task_list_id, data).id

    def get(self, task_list_id: str, task_id: str) -> Task | None:
        return self.get_task(task_list_id, task_id)

    def list(self, task_list_id: str, status: str | None = None, owner: str | None = None) -> list[Task]:
        return self.list_tasks(task_list_id, status=status, owner=owner)

    def update(self, task_list_id: str, task_id: str, updates: Any) -> Task | None:
        return self.update_task(task_list_id, task_id, updates)

    def claim(self, task_list_id: str, task_id: str, claimant: str, check_busy: bool = False) -> TaskClaimResult:
        return self.claim_task(task_list_id, task_id, claimant, check_agent_busy=check_busy)

    @contextmanager
    def _locked(self, task_list_id: str) -> Iterator[Path]:
        tasks_dir = self.ensure_tasks_dir(task_list_id)
        lock_path = tasks_dir / ".lock"
        with lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                # Windows locks a range from the file position, even past EOF.
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield tasks_dir
            finally:
                if os.name == "nt":
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _read_highwatermark(self, tasks_dir: Path) -> int:
        highwater_path = tasks_dir / ".highwatermark"
        try:
            highwater = int((highwater_path.read_text(encoding="utf-8") or "0").strip() or "0")
        except (OSError, ValueError):
            highwater = 0
        for task_path in tasks_dir.glob("*.json"):
            if task_path.stem.isdigit():
                highwater = max(highwater, int(task_path.stem))
        return highwater

    def _write_highwatermark(self, tasks_dir: Path, value: int) -> None:
        (tasks_dir / ".highwatermark").write_text(str(max(0, int(value))), encoding="utf-8")

    def _read_all_tasks(self, tasks_dir: Path) -> list[Task]:
        tasks: list[Task] = []
        for path in tasks_dir.glob("*.json"):
            task = self._read_task_file(path)
            if task is not None:
                tasks.append(task)
        tasks.sort(key=lambda item: task_sort_key(item.id))
        return tasks

    def _read_task(self, tasks_dir: Path, task_id: str) -> Task | None:
        try:
            path = task_path(tasks_dir, task_id)
        except ValueError:
            return None
        return self._read_task_file(path)

    def _read_task_file(self, path: Path) -> Task | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        task = Task.from_dict(data)
        if not task.id:
            task.id = path.stem
        return task

    def _write_task(self, tasks_dir: Path, task: Task) -> None:
        write_json_file(task_path(tasks_dir, task.id), task.to_dict(include_compat=False))


def ensure_tasks_dir(project_state_dir: str | Path, task_list_id: str) -> Path:
    return TaskStore(project_state_dir).ensure_tasks_dir(task_list_id)


def reset_task_list(project_state_dir: str | Path, task_list_id: str) -> None:
    TaskStore(project_state_dir).reset_task_list(task_list_id)


def create_task(project_state_dir: str | Path, task_list_id: str, data: Any) -> Task:
    return TaskStore(project_state_dir).create_task(task_list_id, data)


def get_task(project_state_dir: str | Path, task_list_id: str, task_id: str) -> Task | None:
    return TaskStore(project_state_dir).get_task(task_list_id, task_id)


def list_tasks(project_state_dir: str | Path, task_list_id: str, *, status: str | None = None, owner: str | None = None) -> list[Task]:
    return TaskStore(project_state_dir).list_tasks(task_list_id, status=status, owner=owner)


def update_task(project_state_dir: str | Path, task_list_id: str, task_id: str, updates: Any) -> Task | None:
    return TaskStore(project_state_dir).update_task(task_list_id, task_id, updates)


def delete_task(project_state_dir: str | Path, task_list_id: str, task_id: str) -> bool:
    return TaskStore(project_state_dir).delete_task(task_list_id, task_id)


def block_task(project_state_dir: str | Path, task_list_id: str, from_task_id: str, to_task_id: str) -> tuple[Task, Task]:
    return TaskStore(project_state_dir).block_task(task_list_id, from_task_id, to_task_id)


def claim_task(
    project_state_dir: str | Path,
    task_list_id: str,
    task_id: str,
    claimant: str,
    *,
    check_agent_busy: bool = False,
) -> TaskClaimResult:
    return TaskStore(project_state_dir).claim_task(task_list_id, task_id, claimant, check_agent_busy=check_agent_busy)


def unassign_owner_tasks(
    project_state_dir: str | Path,
    task_list_id: str,
    owner_names: list[str],
    reason: str = "",
) -> list[Task]:
    return TaskStore(project_state_dir).unassign_owner_tasks(task_list_id, owner_names, reason)


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except OSError:
        return
