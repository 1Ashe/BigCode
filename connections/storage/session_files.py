from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from bigcode.coding.context.transcript import Transcript
from bigcode.coding.snapshot import (
    DEFAULT_MAX_SESSION_AGE_DAYS,
    SESSION_COUNTER_FILE,
    SessionListItem,
    SessionSnapshot,
    session_snapshot_path,
    snapshot_from_dict,
)
from bigcode.connections.storage.jsonio import append_jsonl, read_json_file, write_json_file
from bigcode.engine.jsonutil import to_jsonable


class SessionFileStore:
    """Transcript rows, the session counter, snapshots and the resumable-session index."""

    def append_row(self, path: Path, row: dict[str, Any]) -> None:
        append_jsonl(path, row)

    def read_rows(self, path: Path) -> list[tuple[Any, bool]]:
        rows: list[tuple[Any, bool]] = []
        if not path.exists():
            return rows
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append((json.loads(line), False))
                except json.JSONDecodeError:
                    rows.append((None, True))
        return rows

    def next_session_id(self, project_state_dir: Path) -> str:
        counter_path = project_state_dir / SESSION_COUNTER_FILE
        current = _read_counter(counter_path)
        highest = max(current, _highest_session_number(project_state_dir))
        next_number = highest + 1
        try:
            counter_path.parent.mkdir(parents=True, exist_ok=True)
            counter_path.write_text(str(next_number), encoding="utf-8")
        except OSError:
            pass
        return f"session_{next_number:06d}"

    def load_snapshot(self, project_state_dir: Path, session_id: str) -> SessionSnapshot | None:
        data, error = read_json_file(session_snapshot_path(project_state_dir, session_id))
        if error or not data:
            return None
        return snapshot_from_dict(data)

    def save_snapshot(self, project_state_dir: Path, snapshot: SessionSnapshot) -> Path:
        path = session_snapshot_path(project_state_dir, snapshot.session_id)
        data = to_jsonable(snapshot)
        data["updated_at"] = time.time()
        write_json_file(path, data)
        return path

    def list(self, project_state_dir: Path) -> list[SessionListItem]:
        items: dict[str, SessionListItem] = {}
        sessions_dir = project_state_dir / "sessions"
        if sessions_dir.exists():
            for path in sessions_dir.glob("*.json"):
                data, error = read_json_file(path)
                if error or not data:
                    continue
                snapshot = snapshot_from_dict(data)
                if snapshot is None:
                    continue
                items[snapshot.session_id] = SessionListItem(
                    session_id=snapshot.session_id,
                    cwd=snapshot.cwd,
                    model=snapshot.model,
                    message_count=snapshot.message_count,
                    updated_at=snapshot.updated_at,
                    transcript_path=snapshot.transcript_path,
                    snapshot_path=str(path),
                )

        transcripts_dir = project_state_dir / "transcripts"
        if transcripts_dir.exists():
            for path in transcripts_dir.glob("*.jsonl"):
                session_id = path.stem
                if session_id in items:
                    continue
                try:
                    updated_at = path.stat().st_mtime
                except OSError:
                    updated_at = 0.0
                replayed = Transcript(path, self).replay()
                items[session_id] = SessionListItem(
                    session_id=session_id,
                    cwd=replayed.state.cwd,
                    model=replayed.state.model,
                    message_count=len(replayed.messages),
                    updated_at=updated_at,
                    transcript_path=str(path),
                    snapshot_path=None,
                )
        return sorted(items.values(), key=lambda item: item.updated_at, reverse=True)

    def cleanup(self, project_state_dir: Path, *, max_age_days: int = DEFAULT_MAX_SESSION_AGE_DAYS) -> None:
        cutoff = time.time() - max_age_days * 24 * 60 * 60
        for item in self.list(project_state_dir):
            if not item.updated_at or item.updated_at >= cutoff:
                continue
            if item.snapshot_path:
                _unlink_file(Path(item.snapshot_path))
            if item.transcript_path:
                _unlink_file(Path(item.transcript_path))
            _remove_tree(project_state_dir / "tool-results" / item.session_id)


def _unlink_file(path: Path) -> None:
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def _remove_tree(path: Path) -> None:
    if not path.exists():
        return
    try:
        for child in path.iterdir():
            if child.is_dir():
                _remove_tree(child)
            else:
                _unlink_file(child)
        path.rmdir()
    except OSError:
        pass


def _read_counter(path: Path) -> int:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def _highest_session_number(project_state_dir: Path) -> int:
    highest = 0
    for directory, suffix in (
        (project_state_dir / "sessions", ".json"),
        (project_state_dir / "transcripts", ".jsonl"),
    ):
        if not directory.exists():
            continue
        for path in directory.glob(f"session_*{suffix}"):
            number = _session_number(path.name[: -len(suffix)])
            highest = max(highest, number)
    return highest


def _session_number(session_id: str) -> int:
    if not session_id.startswith("session_"):
        return 0
    tail = session_id.removeprefix("session_")
    return int(tail) if tail.isdigit() else 0
