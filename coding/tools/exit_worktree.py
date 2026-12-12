from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy


class ExitWorktreeInput(BaseModel):
    action: str = Field(
        description='"keep" leaves the worktree and branch on disk; "remove" deletes both.',
    )
    discard_changes: Optional[bool] = Field(
        default=None,
        description=(
            'Required true when action is "remove" and the worktree has '
            "uncommitted files or unmerged commits. "
            "The tool will refuse and list them otherwise."
        ),
    )


class ExitWorktreeTool(BaseTool[ExitWorktreeInput, dict]):
    name = "ExitWorktree"
    description = (
        "Exits a worktree session created by EnterWorktree and restores "
        "the original working directory"
    )
    input_model = ExitWorktreeInput
    permission_category = "write"
    state_effect = "workspace_write"
    should_defer = True

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return ctx.services.worktrees is not None

    def is_concurrency_safe(self, input: ExitWorktreeInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: ExitWorktreeInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: ExitWorktreeInput, ctx: ToolExecutionContext) -> ValidationResult:
        if ctx.services.worktrees is None:
            return ValidationResult(False, "Agent session is not available.")
        if input.action not in ("keep", "remove"):
            return ValidationResult(False, 'action must be "keep" or "remove".')
        return ValidationResult(True)

    async def check_permissions(self, input: ExitWorktreeInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Worktree exit allowed.")

    async def call(self, input: ExitWorktreeInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        worktrees = ctx.services.worktrees
        if worktrees is None:
            raise RuntimeError("Agent session is not available.")
        change = await worktrees.exit(input.action, bool(input.discard_changes))
        ctx.apply_workspace(change)
        return ToolResult(change.data)
