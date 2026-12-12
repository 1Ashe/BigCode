from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from bigcode.coding.ports import FileOperations


@dataclass(frozen=True)
class FileSnapshot:
    path: Path
    content: str | None
    exists: bool
    mtime_ns: int | None
    size: int | None
    sha256: str | None
    content_digest: str | None
    offset: int | None
    limit: int | None
    view_kind: Literal["full", "range", "summary", "partial"]
    source: Literal["read", "write", "auto_inject", "summary"]
    is_partial_view: bool
    read_at: float


@dataclass(frozen=True)
class DuplicateReadHit:
    path: Path
    offset: int | None
    limit: int | None
    message: str = "File content for this range is already in context and unchanged on disk."


class ReadFileState:
    def __init__(self, *, max_entries: int = 100) -> None:
        self._snapshots: OrderedDict[Path, FileSnapshot] = OrderedDict()
        self._locks: dict[Path, threading.RLock] = {}
        self._guard = threading.RLock()
        self.max_entries = max_entries

    def clone(self) -> "ReadFileState":
        other = ReadFileState(max_entries=self.max_entries)
        with self._guard:
            other._snapshots = OrderedDict(self._snapshots)
        return other

    def to_snapshot(self) -> list[dict[str, Any]]:
        with self._guard:
            return [_file_snapshot_to_dict(snapshot) for snapshot in self._snapshots.values()]

    def snapshots(self) -> list[FileSnapshot]:
        with self._guard:
            return list(self._snapshots.values())

    def clear(self) -> None:
        with self._guard:
            self._snapshots.clear()

    @classmethod
    def from_snapshot(cls, data: list[dict[str, Any]] | None, *, max_entries: int = 100) -> "ReadFileState":
        state = cls(max_entries=max_entries)
        for item in data or []:
            snapshot = _file_snapshot_from_dict(item)
            if snapshot is not None:
                state.record_read(snapshot.path, snapshot)
        return state

    def merge_written_snapshot(self, path: Path, snapshot: FileSnapshot | None) -> None:
        if snapshot:
            self.record_read(path, snapshot)

    def record_read(self, path: Path, snapshot: FileSnapshot) -> None:
        path = path.resolve(strict=False)
        with self._guard:
            self._snapshots[path] = snapshot
            self._snapshots.move_to_end(path)
            while len(self._snapshots) > self.max_entries:
                self._snapshots.popitem(last=False)

    def get_snapshot(self, path: Path) -> FileSnapshot | None:
        path = path.resolve(strict=False)
        with self._guard:
            snap = self._snapshots.get(path)
            if snap:
                self._snapshots.move_to_end(path)
            return snap

    def check_duplicate_read(self, path: Path, offset: int | None, limit: int | None, fs: FileOperations) -> DuplicateReadHit | None:
        snap = self.get_snapshot(path)
        if not snap or snap.source != "read":
            return None
        if snap.is_partial_view and snap.offset is None and snap.limit is None:
            return None
        if snap.offset != offset or snap.limit != limit:
            return None
        if not self._matches_disk(snap, fs):
            return None
        return DuplicateReadHit(path=path, offset=offset, limit=limit)

    def validate_unchanged(self, path: Path, fs: FileOperations) -> None:
        snap = self.get_snapshot(path)
        if not snap:
            raise RuntimeError("File must be read before editing.")
        if snap.is_partial_view or snap.offset is not None or snap.limit is not None:
            raise RuntimeError("File must be fully read before editing.")
        if not self._matches_disk(snap, fs):
            raise RuntimeError("File changed on disk since it was read.")

    def refresh_after_write(self, path: Path, content: str, fs: FileOperations) -> FileSnapshot:
        snapshot = make_snapshot(path, content=content, content_digest=digest_text(content), offset=None, limit=None, source="write", is_partial_view=False, fs=fs)
        self.record_read(path, snapshot)
        return snapshot

    def mark_partial_view(self, path: Path) -> None:
        path = path.resolve(strict=False)
        with self._guard:
            snap = self._snapshots.get(path)
            if snap is None:
                return
            self._snapshots[path] = replace(snap, view_kind="partial", is_partial_view=True)
            self._snapshots.move_to_end(path)

    def lock_for(self, path: Path) -> threading.RLock:
        path = path.resolve(strict=False)
        with self._guard:
            lock = self._locks.get(path)
            if lock is None:
                lock = threading.RLock()
                self._locks[path] = lock
            return lock

    def _matches_disk(self, snap: FileSnapshot, fs: FileOperations) -> bool:
        if not fs.exists(snap.path):
            return not snap.exists
        stat = fs.stat(snap.path)
        if stat.st_size != snap.size:
            return False
        if stat.st_mtime_ns != snap.mtime_ns:
            if snap.content is None:
                return fs.sha256(snap.path) == snap.sha256
            try:
                return fs.read_text(snap.path, errors="replace") == snap.content
            except OSError:
                return False
        return True


def make_snapshot(
    path: Path,
    *,
    content: str | None,
    content_digest: str | None,
    offset: int | None,
    limit: int | None,
    source: Literal["read", "write", "auto_inject", "summary"],
    is_partial_view: bool,
    fs: FileOperations,
) -> FileSnapshot:
    path = path.resolve(strict=False)
    exists = fs.exists(path)
    stat = fs.stat(path) if exists else None

    return FileSnapshot(
        path=path,
        content=content,
        exists=exists,
        mtime_ns=stat.st_mtime_ns if stat else None,
        size=stat.st_size if stat else None,
        sha256=fs.sha256(path) if exists and fs.is_file(path) else None,
        content_digest=content_digest,
        offset=offset,
        limit=limit,
        view_kind="partial" if is_partial_view else ("range" if offset is not None or limit is not None else "full"),
        source=source,
        is_partial_view=is_partial_view,
        read_at=time.time(),
    )


def digest_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _file_snapshot_to_dict(snapshot: FileSnapshot) -> dict[str, Any]:
    return {
        "path": str(snapshot.path),
        "content": snapshot.content,
        "exists": snapshot.exists,
        "mtime_ns": snapshot.mtime_ns,
        "size": snapshot.size,
        "sha256": snapshot.sha256,
        "content_digest": snapshot.content_digest,
        "offset": snapshot.offset,
        "limit": snapshot.limit,
        "view_kind": snapshot.view_kind,
        "source": snapshot.source,
        "is_partial_view": snapshot.is_partial_view,
        "read_at": snapshot.read_at,
    }


def _file_snapshot_from_dict(data: dict[str, Any]) -> FileSnapshot | None:
    try:
        return FileSnapshot(
            path=Path(str(data["path"])).resolve(strict=False),
            content=data.get("content") if isinstance(data.get("content"), str) else None,
            exists=bool(data.get("exists")),
            mtime_ns=_optional_int(data.get("mtime_ns")),
            size=_optional_int(data.get("size")),
            sha256=data.get("sha256") if isinstance(data.get("sha256"), str) else None,
            content_digest=data.get("content_digest") if isinstance(data.get("content_digest"), str) else None,
            offset=_optional_int(data.get("offset")),
            limit=_optional_int(data.get("limit")),
            view_kind=_coerce_view_kind(data.get("view_kind")),
            source=_coerce_source(data.get("source")),
            is_partial_view=bool(data.get("is_partial_view")),
            read_at=float(data.get("read_at") or 0.0),
        )
    except Exception:
        return None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _coerce_view_kind(value: Any) -> Literal["full", "range", "summary", "partial"]:
    return value if value in {"full", "range", "summary", "partial"} else "partial"


def _coerce_source(value: Any) -> Literal["read", "write", "auto_inject", "summary"]:
    return value if value in {"read", "write", "auto_inject", "summary"} else "read"
