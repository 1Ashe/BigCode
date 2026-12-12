from __future__ import annotations

from pydantic import BaseModel

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permissions import build_permission_target, check_content_policy, check_mode_policy_for_target


class WebSearchInput(BaseModel):
    """工具输入模型。

    Pydantic 会根据这些字段校验模型传进来的参数，字段类型就是最重要的阅读线索。
    """
    query: str


class WebSearchTool(BaseTool[WebSearchInput, dict]):
    name = "WebSearch"
    description = (
        "Search the web only when a real search backend is configured. For current or external facts, prefer a "
        "configured search backend or use Tool_Search to discover deferred/MCP search tools. If no backend is "
        "configured, this tool reports that it is unavailable instead of performing a placeholder search."
    )
    input_model = WebSearchInput
    permission_category = "network"
    state_effect = "external"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return True

    def is_concurrency_safe(self, input: WebSearchInput, ctx: ToolExecutionContext) -> bool:
        return True

    def is_read_only(self, input: WebSearchInput, ctx: ToolExecutionContext) -> bool:
        return True

    async def validate_input(self, input: WebSearchInput, ctx: ToolExecutionContext) -> ValidationResult:
        if not input.query.strip():
            return ValidationResult(False, "query must not be empty.")
        return ValidationResult(True)

    async def check_permissions(self, input: WebSearchInput, ctx: ToolExecutionContext) -> PermissionDecision:
        target = build_permission_target(self, input)
        decision = check_content_policy(target, ctx)
        if decision:
            return decision
        decision = check_mode_policy_for_target(target, ctx, self)
        if decision:
            return decision
        if ctx.permission_context.mode == "plan":
            return PermissionDecision("passthrough", updated_input=input)
        return PermissionDecision("allow", message="Placeholder WebSearch allowed to fail fast.", updated_input=input)

    async def call(self, input: WebSearchInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        raise RuntimeError(
            "WebSearch backend is not configured. Use Tool_Search to discover MCP search tools or configure a real web search backend."
        )
