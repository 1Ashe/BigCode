from __future__ import annotations

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permissions import build_permission_target, check_content_policy, check_mode_policy_for_target
from bigcode.coding.tools.read_file_state import digest_text, make_snapshot


class ReadInput(BaseModel):
    """工具输入模型。

    Pydantic 会根据这些字段校验模型传进来的参数，字段类型就是最重要的阅读线索。
    """
    file_path: str
    offset: int | None = Field(default=None, ge=0)
    limit: int | None = Field(default=None, ge=1)


class ReadTool(BaseTool[ReadInput, dict]):
    name = "Read"
    aliases = ("ReadFile",)
    description = (
        "Read a UTF-8 text file from the workspace. Use this before editing or overwriting existing files, "
        "and whenever you need exact file contents with line numbers. Provide file_path plus optional line "
        "offset/limit for large files. This records a read snapshot used by Edit and Write to avoid overwriting "
        "external changes; it is read-only but may expose sensitive file contents."
    )
    input_model = ReadInput
    permission_category = "read"
    state_effect = "read_file_state"
    max_result_chars = 120_000

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return True

    def is_concurrency_safe(self, input: ReadInput, ctx: ToolExecutionContext) -> bool:
        return True

    def is_read_only(self, input: ReadInput, ctx: ToolExecutionContext) -> bool:
        return True

    async def validate_input(self, input: ReadInput, ctx: ToolExecutionContext) -> ValidationResult:
        try:
            resolved = ctx.fs.resolve(input.file_path, ctx.cwd, ctx.workspace_roots, must_exist=True)
        except Exception as exc:
            return ValidationResult(False, str(exc))
        if not ctx.fs.is_file(resolved.resolved):
            return ValidationResult(False, "Read only supports regular files.")
        return ValidationResult(True)

    async def check_permissions(self, input: ReadInput, ctx: ToolExecutionContext) -> PermissionDecision:
        target = build_permission_target(self, input)
        decision = check_content_policy(target, ctx)
        if decision:
            return decision
        decision = check_mode_policy_for_target(target, ctx, self)
        if decision:
            return decision
        try:
            resolved = ctx.fs.resolve(input.file_path, ctx.cwd, ctx.workspace_roots, must_exist=True)
        except Exception as exc:
            return PermissionDecision("deny", message=str(exc), reason="path-resolution", updated_input=input, decision_reason={"type": "safetyCheck"})
        if resolved.inside_workspace:
            return PermissionDecision("allow", message="Workspace read allowed.", updated_input=input)
        return PermissionDecision("ask", message="Read permission required.", updated_input=input)

    async def call(self, input: ReadInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        resolved = ctx.fs.resolve(input.file_path, ctx.cwd, ctx.workspace_roots, must_exist=True)
        if not ctx.fs.is_file(resolved.resolved):
            raise RuntimeError("Read only supports regular files.")

        hit = ctx.read_file_state.check_duplicate_read(resolved.resolved, input.offset, input.limit, ctx.fs)
        if hit:
            return ToolResult({"type": "file_unchanged", "file_path": str(input.file_path), "message": hit.message})
        raw = ctx.fs.read_text(resolved.resolved, errors="replace")
        lines = raw.splitlines()

        start = input.offset or 0
        selected = lines[start : start + input.limit] if input.limit is not None else lines[start:]
        content = "\n".join(f"{i + 1}: {line}" for i, line in enumerate(selected, start=start))
        partial = input.offset is not None or input.limit is not None

        ctx.read_file_state.record_read(
            resolved.resolved,
            make_snapshot(
                resolved.resolved,
                content=raw if not partial else content,
                content_digest=digest_text(raw if not partial else content),
                offset=input.offset,
                limit=input.limit,
                source="read",
                is_partial_view=partial,
                fs=ctx.fs,
            ),
        )
        return ToolResult(
            {
                "type": "text",
                "file_path": str(resolved.resolved),
                "content": content,
                "line_count": len(lines),
                "partial": partial,
            }
        )
