from __future__ import annotations

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy


class AgentToolInput(BaseModel):
    prompt: str
    description: str
    subagent_type: str | None = None
    model: str | None = None
    run_in_background: bool = False
    name: str | None = None
    isolation: str | None = None
    team_name: str | None = Field(
        default=None,
        description=(
            "REQUIRED when creating team members. Spawns the agent as a long-running "
            "teammate under this team (created via TeamCreate). Unlike regular sub-agents, "
            "team members run in their own terminal, persist after the lead returns, and "
            "communicate with each other via SendMessage. Without team_name the agent "
            "runs as a one-shot sub-agent that blocks and returns inline."
        ),
    )


class AgentTool(BaseTool[AgentToolInput, dict]):
    name = "Agent"
    description = (
        "Launch a sub-agent to handle a task in an isolated context. "
        "Use subagent_type to select a predefined agent type (e.g. Explore, Plan, general-purpose), "
        "or leave it empty to fork the current conversation. "
        "Use team_name to spawn a teammate in an existing team."
    )
    input_model = AgentToolInput
    permission_category = "agent"
    state_effect = "external"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return ctx.services.agents is not None

    def is_concurrency_safe(self, input: AgentToolInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: AgentToolInput, ctx: ToolExecutionContext) -> bool:
        agents = ctx.services.agents
        return bool(
            agents and input.subagent_type and agents.is_plan_agent(input.subagent_type) and not input.run_in_background
        )

    async def validate_input(self, input: AgentToolInput, ctx: ToolExecutionContext) -> ValidationResult:
        if not input.prompt.strip():
            return ValidationResult(False, "prompt must not be empty.")
        if not input.description.strip():
            return ValidationResult(False, "description must not be empty.")
        if input.team_name and not (input.name or "").strip():
            return ValidationResult(False, "name is required when team_name is provided.")
        if input.isolation and input.isolation not in {"worktree"}:
            return ValidationResult(False, "isolation must be 'worktree' when provided.")
        if input.subagent_type and ctx.services.agents is not None:
            error = ctx.services.agents.agent_type_error(input.subagent_type)
            if error:
                return ValidationResult(False, error)
        return ValidationResult(True)

    async def check_permissions(self, input: AgentToolInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Agent launch allowed.")

    async def call(self, input: AgentToolInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        agents = ctx.services.agents
        if agents is None:
            raise RuntimeError("Agent session is not available; run this task in the main session.")
        return ToolResult(await agents.launch(input))
