"""Interfaces the coding layer requires from storage and system adapters.

Implementations live in ``bigcode.connections`` and are supplied by
``bigcode.bootstrap``; nothing under ``bigcode.coding`` imports them.
"""
from __future__ import annotations

import os
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

from .snapshot import SessionListItem, SessionSnapshot


class TranscriptJournal(Protocol):
    """Append-only JSONL rows of a transcript."""

    def append_row(self, path: Path, row: dict[str, Any]) -> None: ...
    def read_rows(self, path: Path) -> list[tuple[Any, bool]]:
        """Every row of the file, each with a flag marking a line that failed to parse."""
        ...


class SessionFiles(TranscriptJournal, Protocol):
    """Transcripts plus the per-project session counter, snapshots and resumable index."""

    def next_session_id(self, project_state_dir: Path) -> str: ...
    def load_snapshot(self, project_state_dir: Path, session_id: str) -> SessionSnapshot | None: ...
    def save_snapshot(self, project_state_dir: Path, snapshot: SessionSnapshot) -> Path: ...
    def list(self, project_state_dir: Path) -> list[SessionListItem]: ...
    def cleanup(self, project_state_dir: Path, *, max_age_days: int = 30) -> None: ...


class FileReader(Protocol):
    """Read-only access to configuration, resources and instruction files.

    ``glob`` and ``list_dir`` return entries in directory order; callers sort when it matters.
    """

    def exists(self, path: Path) -> bool: ...
    def is_file(self, path: Path) -> bool: ...
    def is_dir(self, path: Path) -> bool: ...
    def read_text(self, path: Path, *, errors: str = "strict") -> str: ...
    def read_json(self, path: Path) -> tuple[dict[str, Any] | None, str | None]: ...
    def list_dir(self, path: Path) -> list[Path]: ...
    def glob(self, path: Path, pattern: str) -> list[Path]: ...
    def resolve(self, path: Path, *, strict: bool = False) -> Path: ...
    def load_module(self, path: Path, name: str) -> Any:
        """Execute a Python file as a module, or return None when it cannot be loaded."""
        ...
    def builtin_skills(self) -> list[tuple[str, Path]]:
        """(directory name, directory) of every built-in skill, sorted by name."""
        ...
    def builtin_agents(self) -> list[tuple[str, Path]]:
        """(file name, file) of every built-in agent definition, sorted by name."""
        ...


@dataclass(frozen=True)
class ResolvedPath:
    requested: Path
    resolved: Path
    exists: bool
    parent_resolved: Path
    inside_workspace: bool
    workspace_root: Path | None
    is_symlink_escape: bool


class FileOperations(Protocol):
    """Workspace file access for the built-in file tools and their read-state tracking."""

    def resolve(self, requested: str | Path, cwd: Path, workspace_roots: list[Path], *, must_exist: bool = False) -> ResolvedPath:
        """Resolve a requested path and report whether it stays inside the workspace."""
        ...
    def resolve_strict(self, path: Path) -> Path: ...
    def exists(self, path: Path) -> bool: ...
    def is_file(self, path: Path) -> bool: ...
    def is_dir(self, path: Path) -> bool: ...
    def stat(self, path: Path) -> "os.stat_result": ...
    def read_text(self, path: Path, *, errors: str = "strict") -> str: ...
    def sha256(self, path: Path) -> str: ...
    def write_text(self, path: Path, content: str) -> None:
        """Write through a temporary file beside the target, creating missing parent directories."""
        ...
    def glob(self, base: Path, pattern: str) -> list[Path]: ...
    def rglob(self, base: Path, pattern: str) -> list[Path]: ...


@dataclass(frozen=True)
class CommandResult:
    stdout: bytes
    stderr: bytes
    returncode: int
    sandboxed: bool = False


class ProcessTimeoutError(RuntimeError):
    """The command was killed after exceeding its timeout."""


class ProcessRunner(Protocol):
    """Runs shell commands on the host, applying the session's sandbox policy."""

    def run(
        self,
        command: str,
        *,
        timeout: float,
        cwd: Path | None = None,
        sandbox_config: Any | None = None,
        dangerously_disable_sandbox: bool = False,
        merge_stderr: bool = False,
    ) -> Awaitable[CommandResult]: ...


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    headers: dict[str, str]
    text: str
    url: str


class HttpClient(Protocol):
    async def get(self, url: str, *, headers: dict[str, str]) -> HttpResponse: ...
    async def __aenter__(self) -> "HttpClient": ...
    async def __aexit__(self, *exc_info: Any) -> None: ...


class HttpOperations(Protocol):
    """Outbound HTTP; redirects are not followed, so the caller decides where to go next."""

    def client(self, timeout: float) -> HttpClient: ...
    async def request(
        self, method: str, url: str, *, headers: Mapping[str, str], body: str | None = None, timeout: float
    ) -> tuple[int, str]: ...


@dataclass(frozen=True)
class PaneInfo:
    pane_id: str


class Panes(Protocol):
    """Optional terminal panes (tmux or iTerm2) that host teammates in their own window."""

    def stage_prompt(self, prompt_file: Path, prompt: str, transcript_path: Path) -> None: ...
    def spawn(self, backend: str, **options: Any) -> PaneInfo: ...
    def send_keys(self, pane_id: str, keys: str = "") -> None: ...
    def kill(self, pane_id: str) -> None: ...


class SandboxPlatform(Protocol):
    """Whether this host can run the sandbox."""

    def detect_platform(self) -> str: ...
    def check_dependencies(self) -> Any: ...
    def temp_dir(self) -> str:
        """Where the host keeps temporary files."""
        ...
