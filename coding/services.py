from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from bigcode.coding.config import RuntimeConfig
from bigcode.coding.memory import MemoryStore
from bigcode.coding.ports import FileOperations, FileReader, HttpOperations, Panes, ProcessRunner, SandboxPlatform
from bigcode.coding.plan import PlanStorage
from bigcode.coding.ports import SessionFiles
from bigcode.coding.tasks import TaskStorage
from bigcode.coding.teams.files import TeamFiles
from bigcode.coding.teams.models import BackendType
from bigcode.coding.tools.artifacts import ArtifactStore
from bigcode.models.types import ResolvedModel


class ModelFactory(Protocol):
    def __call__(self, model: ResolvedModel, /) -> Any: ...


@dataclass(frozen=True)
class SessionServices:
    model_factory: ModelFactory
    worktree: Any
    mcp: Any
    files: SessionFiles
    artifact_store: Callable[[Path, str], ArtifactStore]
    plan_store: Callable[[Path], PlanStorage]
    task_store: Callable[[Path], TaskStorage]
    team_files: TeamFiles
    memory_store: Callable[[RuntimeConfig], MemoryStore]
    reader: FileReader
    fs: FileOperations
    process: ProcessRunner
    http: HttpOperations
    panes: Panes
    sandbox: SandboxPlatform
    worktree_changes: Callable[[str, str], Any]
    probe_provider: Callable[..., Any]
    detect_backend: Callable[[str, bool], BackendType]
    owns_mcp: bool
    child_factory: Callable[..., Any]
    approval: Callable[..., Any] | None = None
    plan_approval: Callable[..., Any] | None = None
    question: Callable[..., Any] | None = None
    command: Callable[..., Any] | None = None
