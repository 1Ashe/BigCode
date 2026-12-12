from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any, Awaitable, Callable, Generic, Literal, TypeVar

from pydantic import BaseModel

from bigcode.coding.ports import FileOperations, HttpOperations, ProcessRunner
from bigcode.coding.tools.ports import ToolServices, WorkspaceChange


InputT = TypeVar("InputT", bound=BaseModel)
OutputT = TypeVar("OutputT")

PermissionBehavior = Literal["allow", "deny", "ask", "passthrough"]
PermissionDecisionReasonType = Literal["ordinary", "rule", "safetyCheck", "requiresUserInteraction", "mode"]
PermissionCategory = Literal["read", "write", "edit", "delete", "bash", "network", "agent", "skill", "mcp", "state"]
StateEffect = Literal["none", "read_file_state", "workspace_write", "app_state", "external"]


@dataclass
class ValidationResult:
    ok: bool
    message: str = ""
    error_code: int = 0


@dataclass
class PermissionDecision:
    behavior: PermissionBehavior
    message: str = ""
    updated_input: BaseModel | None = None
    reason: str = ""
    rule: str | None = None
    decision_reason: dict[str, Any] = field(default_factory=dict)

    @property
    def reason_type(self) -> str:
        return str(self.decision_reason.get("type") or "ordinary")


@dataclass
class ToolResult(Generic[OutputT]):
    data: OutputT
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolRunResult(Generic[OutputT]):
    tool_use_id: str
    tool_name: str
    output: ToolResult[OutputT] | None = None
    is_error: bool = False
    error_message: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolExecutionContext:
    cwd: Path
    workspace_roots: list[Path]
    permission_context: "ToolPermissionContext"
    read_file_state: "ReadFileState"
    abort_event: Event
    session_id: str
    is_non_interactive_session: bool = False
    plan_state: "PlanModeState | None" = None
    plan_store: Any | None = None
    skill_registry: Any | None = None
    mcp_manager: Any | None = None
    artifact_store: Any | None = None
    project_state_dir: Path | None = None
    tool_registry: Any | None = None
    approval_callback: Callable[[str], Awaitable[bool]] | None = None
    plan_approval_callback: Callable[[str, str], Awaitable[dict[str, Any]]] | None = None
    terminal_interaction_callback: Callable[[Callable[[], Any]], Awaitable[Any]] | None = None
    approval_cache: dict[str, bool] | None = None
    force_turn_end: bool = False
    sandbox_config: Any | None = None
    hook_engine: Any | None = None
    fs: FileOperations | None = None
    process: ProcessRunner | None = None
    http: HttpOperations | None = None
    services: ToolServices = field(default_factory=ToolServices)
    question_callback: Callable[[list[Any]], Awaitable[list[dict]]] | None = None

    def apply_workspace(self, change: WorkspaceChange) -> None:
        self.cwd = change.cwd
        self.workspace_roots = list(change.workspace_roots)
        self.sandbox_config = change.sandbox_config


class BaseTool(ABC, Generic[InputT, OutputT]):
    name: str
    aliases: tuple[str, ...] = ()
    description: str = ""
    input_model: type[InputT]
    permission_category: PermissionCategory
    state_effect: StateEffect = "external"
    max_result_chars: int = 100_000
    should_defer: bool = False
    always_load: bool = False
    is_mcp: bool = False
    search_hint: str = ""

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return True

    def is_concurrency_safe(self, input: InputT, ctx: ToolExecutionContext) -> bool:
        return self.is_read_only(input, ctx)

    def is_read_only(self, input: InputT, ctx: ToolExecutionContext) -> bool:
        return self.state_effect == "none"

    async def validate_input(self, input: InputT, ctx: ToolExecutionContext) -> ValidationResult:
        return ValidationResult(ok=True)

    async def check_permissions(self, input: InputT, ctx: ToolExecutionContext) -> PermissionDecision:
        return PermissionDecision(behavior="passthrough", updated_input=input)

    def json_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    @abstractmethod
    async def call(
        self,
        input: InputT,
        ctx: ToolExecutionContext,
        on_progress: Any | None = None,
    ) -> ToolResult[OutputT]:
        raise NotImplementedError


class EmptyInput(BaseModel):
    """工具输入模型。

    Pydantic 会根据这些字段校验模型传进来的参数，字段类型就是最重要的阅读线索。
    """
    pass
