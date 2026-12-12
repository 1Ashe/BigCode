from __future__ import annotations

import secrets
from typing import Optional

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy


class EnterWorktreeInput(BaseModel):
    name: Optional[str] = Field(
        default=None,
        description=(
            'Optional name for the worktree. Each "/"-separated segment may '
            "contain only letters, digits, dots, underscores, and dashes; "
            "max 64 chars total. A random name is generated if not provided."
        ),
    )


class EnterWorktreeTool(BaseTool[EnterWorktreeInput, dict]):
    name = "EnterWorktree"
    description = "Creates an isolated worktree (via git) and switches the session into it"
    input_model = EnterWorktreeInput
    permission_category = "write"
    state_effect = "workspace_write"
    should_defer = True

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return ctx.services.worktrees is not None

    def is_concurrency_safe(self, input: EnterWorktreeInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: EnterWorktreeInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: EnterWorktreeInput, ctx: ToolExecutionContext) -> ValidationResult:
        if ctx.services.worktrees is None:
            return ValidationResult(False, "Agent session is not available.")
        return ValidationResult(True)

    async def check_permissions(self, input: EnterWorktreeInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Worktree creation allowed.")

    async def call(self, input: EnterWorktreeInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        worktrees = ctx.services.worktrees
        if worktrees is None:
            raise RuntimeError("Agent session is not available.")
        change = await worktrees.enter(input.name or f"wt-{secrets.token_hex(4)}")
        ctx.apply_workspace(change)
        return ToolResult(change.data)
