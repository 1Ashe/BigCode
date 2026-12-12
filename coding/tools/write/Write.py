from __future__ import annotations

from pydantic import BaseModel

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permissions import build_permission_target, check_content_policy, check_mode_policy_for_target


class WriteInput(BaseModel):
    """工具输入模型。

    Pydantic 会根据这些字段校验模型传进来的参数，字段类型就是最重要的阅读线索。
    """
    file_path: str
    content: str


class WriteTool(BaseTool[WriteInput, dict]):
    name = "Write"
    description = (
        "Create a new workspace text file or replace an entire existing text file. Use this when generating a "
        "whole file is clearer than a small string replacement. For existing files, read the file first so the "
        "snapshot guard can detect external changes. The target must stay inside the workspace and may require "
        "write permission."
    )
    input_model = WriteInput
    permission_category = "write"
    state_effect = "workspace_write"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return True

    def is_concurrency_safe(self, input: WriteInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: WriteInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: WriteInput, ctx: ToolExecutionContext) -> ValidationResult:
        try:
            resolved = ctx.fs.resolve(input.file_path, ctx.cwd, ctx.workspace_roots, must_exist=False)
        except Exception as exc:
            return ValidationResult(False, str(exc))
        if not resolved.inside_workspace:
            return ValidationResult(False, "Write target is outside workspace.")
        return ValidationResult(True)

    async def check_permissions(self, input: WriteInput, ctx: ToolExecutionContext) -> PermissionDecision:
        target = build_permission_target(self, input)
        decision = check_content_policy(target, ctx)
        if decision:
            return decision
        decision = check_mode_policy_for_target(target, ctx, self)
        if decision:
            return decision
        try:
            resolved = ctx.fs.resolve(input.file_path, ctx.cwd, ctx.workspace_roots, must_exist=False)
        except Exception as exc:
            return PermissionDecision("deny", message=str(exc), reason="path-resolution", updated_input=input, decision_reason={"type": "safetyCheck"})
        if not resolved.inside_workspace:
            return PermissionDecision("deny", message="Write target is outside workspace.", reason="workspace", updated_input=input, decision_reason={"type": "safetyCheck"})
        if ctx.permission_context.mode == "acceptEdits":
            return PermissionDecision("allow", message="Workspace write allowed by acceptEdits mode.", updated_input=input, decision_reason={"type": "mode"})
        return PermissionDecision("passthrough", updated_input=input)

    async def call(self, input: WriteInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        resolved = ctx.fs.resolve(input.file_path, ctx.cwd, ctx.workspace_roots, must_exist=False)
        if not resolved.inside_workspace:
            raise RuntimeError("Write target is outside workspace.")
        lock = ctx.read_file_state.lock_for(resolved.resolved)
        with lock:
            if resolved.exists:
                ctx.read_file_state.validate_unchanged(resolved.resolved, ctx.fs)
            ctx.fs.write_text(resolved.resolved, input.content)
            snapshot = ctx.read_file_state.refresh_after_write(resolved.resolved, input.content, ctx.fs)
        return ToolResult({"file_path": str(resolved.resolved), "bytes": len(input.content.encode("utf-8"))}, {"snapshot": snapshot})
