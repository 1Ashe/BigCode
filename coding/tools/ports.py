from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Protocol

if TYPE_CHECKING:
    from bigcode.coding.sandbox.models import SandboxConfig
    from bigcode.coding.ports import Panes
    from bigcode.coding.tasks import TaskStorage
    from bigcode.coding.tools.agent_tool import AgentToolInput


@dataclass(frozen=True, slots=True)
class ToolIdentity:
    task_list_id: str | None = None
    team_name: str | None = None
    team_role: str | None = None
    teammate_name: str | None = None
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class WorkspaceChange:
    data: dict[str, object]
    cwd: Path
    workspace_roots: tuple[Path, ...]
    sandbox_config: SandboxConfig | None


class WorktreeOperations(Protocol):
    async def enter(self, name: str) -> WorkspaceChange: ...
    async def exit(self, action: str, discard_changes: bool) -> WorkspaceChange: ...


class AgentOperations(Protocol):
    def is_plan_agent(self, name: str) -> bool: ...
    def agent_type_error(self, name: str) -> str | None: ...
    async def launch(self, request: AgentToolInput) -> dict[str, object]: ...


class TeamOperations(Protocol):
    def create(self, name: str, description: str) -> dict[str, object]: ...
    def delete(self, name: str) -> dict[str, object]: ...


class VerificationRecorder(Protocol):
    def __call__(self, *, command: str, exit_code: int | None) -> None: ...


@dataclass(frozen=True, slots=True)
class ToolServices:
    # Read identity at call time: a single batch can create a team and then claim tasks.
    identity: Callable[[], ToolIdentity] = ToolIdentity
    agents: AgentOperations | None = None
    teams: TeamOperations | None = None
    worktrees: WorktreeOperations | None = None
    load_skill: Callable[[str, str], list[str]] | None = None
    record_loaded_skill: Callable[[str], None] | None = None
    record_last_verification: VerificationRecorder | None = None
    open_tasks: Callable[[Path], "TaskStorage"] | None = None
    panes: "Panes | None" = None
