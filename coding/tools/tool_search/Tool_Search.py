from __future__ import annotations

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult


class ToolSearchInput(BaseModel):
    query: str = Field(description="Search keywords, or select:<tool_name>[,<tool_name>...] for exact deferred tool selection.")
    max_results: int = Field(default=5, ge=1, le=20)


class ToolSearchTool(BaseTool[ToolSearchInput, dict]):
    name = "Tool_Search"
    aliases = ("ToolSearch",)
    description = (
        "Search deferred tools and load their full schemas for future tool calls. Use this when you need a "
        "specialized or MCP tool. Query by keywords, or use select:<tool_name>[,<tool_name>...] for exact names. "
        "After a match is loaded, call the returned tool by its schema in a later step."
    )
    input_model = ToolSearchInput
    permission_category = "read"
    state_effect = "none"
    always_load = True
    search_hint = "deferred tool discovery search select mcp schema"

    def __init__(self) -> None:
        self._base_description = self.description
        self._mcp_source_descriptions: list[tuple[str, str]] = []

    def set_mcp_sources(self, sources: list[tuple[str, str]]) -> None:
        self._mcp_source_descriptions = sources
        if sources:
            lines = [
                self._base_description,
                "",
                "Available MCP tool sources (use Tool_Search to discover individual tools):",
            ]
            for name, sdesc in sources:
                lines.append(f"- {name}: {sdesc}")
            self.description = "\n".join(lines)
        else:
            self.description = self._base_description

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return True

    def is_concurrency_safe(self, input: ToolSearchInput, ctx: ToolExecutionContext) -> bool:
        return self.is_read_only(input, ctx)

    def is_read_only(self, input: ToolSearchInput, ctx: ToolExecutionContext) -> bool:
        return True

    async def validate_input(self, input: ToolSearchInput, ctx: ToolExecutionContext) -> ValidationResult:
        return ValidationResult(True)

    async def check_permissions(self, input: ToolSearchInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return PermissionDecision("passthrough", updated_input=input)

    async def call(self, input: ToolSearchInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        registry = ctx.tool_registry
        if registry is None:
            raise RuntimeError("Tool registry is not configured.")

        query = input.query.strip()
        total_deferred = len(registry.deferred_tools())
        if query.lower().startswith("select:"):
            names = [name.strip() for name in query.split(":", 1)[1].split(",") if name.strip()]
            tools = registry.find_deferred_by_names(names)
            missing = [name for name in names if registry.get(name) is None]
            mode = "select"
        elif not query:
            tools = registry.deferred_tools()[:input.max_results]
            missing = []
            mode = "list"
        else:
            matches = registry.search_deferred(query, max_results=input.max_results)
            tools = [match.tool for match in matches]
            missing = []
            mode = "search"

        discovered = registry.mark_discovered_many([tool.name for tool in tools])
        schemas = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.json_schema(),
            }
            for tool in tools
        ]
        result: dict = {
            "query": query,
            "mode": mode,
            "matches": [tool.name for tool in tools],
            "schemas": schemas,
            "discovered": discovered,
            "missing": missing,
            "total_deferred_tools": total_deferred,
            "all_discovered": sorted(registry.discovered_tool_names()),
        }
        if ctx.mcp_manager is not None:
            summaries = ctx.mcp_manager.server_summaries()
            if summaries:
                result["mcp_servers"] = [{"name": name, "description": desc} for name, desc in summaries]
        return ToolResult(result)
