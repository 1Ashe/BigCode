from __future__ import annotations

from pydantic import BaseModel

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permissions import build_permission_target, check_content_policy, check_mode_policy_for_target


class GlobInput(BaseModel):
    """工具输入模型。

    Pydantic 会根据这些字段校验模型传进来的参数，字段类型就是最重要的阅读线索。
    """
    pattern: str
    path: str | None = None


class GlobTool(BaseTool[GlobInput, dict]):
    name = "Glob"
    description = (
        "Find workspace files by glob pattern. Use this to discover filenames or narrow candidate paths before "
        "reading content. Provide pattern and optional base path directory. It returns regular files only, caps "
        "results, and is read-only."
    )
    input_model = GlobInput
    permission_category = "read"
    state_effect = "none"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return True

    def is_concurrency_safe(self, input: GlobInput, ctx: ToolExecutionContext) -> bool:
        return True

    def is_read_only(self, input: GlobInput, ctx: ToolExecutionContext) -> bool:
        return True

    async def validate_input(self, input: GlobInput, ctx: ToolExecutionContext) -> ValidationResult:
        if not input.pattern:
            return ValidationResult(False, "pattern must not be empty.")
        try:
            base = ctx.fs.resolve(input.path or ".", ctx.cwd, ctx.workspace_roots, must_exist=True).resolved
        except Exception as exc:
            return ValidationResult(False, str(exc))
        if not ctx.fs.is_dir(base):
            return ValidationResult(False, "Glob path must be a directory.")
        return ValidationResult(True)

    async def check_permissions(self, input: GlobInput, ctx: ToolExecutionContext) -> PermissionDecision:
        target = build_permission_target(self, input)
        decision = check_content_policy(target, ctx)
        if decision:
            return decision
        decision = check_mode_policy_for_target(target, ctx, self)
        if decision:
            return decision
        try:
            resolved = ctx.fs.resolve(input.path or ".", ctx.cwd, ctx.workspace_roots, must_exist=True)
        except Exception as exc:
            return PermissionDecision("deny", message=str(exc), reason="path-resolution", updated_input=input, decision_reason={"type": "safetyCheck"})
        if resolved.inside_workspace:
            return PermissionDecision("allow", message="Workspace read allowed.", updated_input=input)
        return PermissionDecision("ask", message="Read permission required.", updated_input=input)

    async def call(self, input: GlobInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        base = ctx.fs.resolve(input.path or ".", ctx.cwd, ctx.workspace_roots, must_exist=True).resolved
        if not ctx.fs.is_dir(base):
            raise RuntimeError("Glob path must be a directory.")
        matches = sorted(str(p.relative_to(ctx.cwd)) if _inside(p, ctx.cwd) else str(p) for p in ctx.fs.glob(base, input.pattern) if ctx.fs.is_file(p))
        return ToolResult({"matches": matches[:1000], "truncated": len(matches) > 1000, "count": len(matches)})


def _inside(path, root) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
