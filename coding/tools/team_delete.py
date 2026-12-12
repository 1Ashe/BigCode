from __future__ import annotations

from pydantic import BaseModel

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy


class TeamDeleteInput(BaseModel):
    team_name: str


class TeamDeleteTool(BaseTool[TeamDeleteInput, dict]):
    name = "TeamDelete"
    description = (
        "Cleanup after integration only. Delete an Agent Team after the lead has "
        "already integrated teammate commits into the current workspace and verified "
        "the user-visible result. Terminates all pane processes, removes worktrees, "
        "cleans up mailbox and team directory. Requires all members to be idle. "
        "Do not call before integration because removed worktrees can no longer be used "
        "as the source for merging or cherry-picking teammate work."
    )
    input_model = TeamDeleteInput
    permission_category = "state"
    state_effect = "app_state"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return ctx.services.teams is not None

    def is_concurrency_safe(self, input: TeamDeleteInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: TeamDeleteInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: TeamDeleteInput, ctx: ToolExecutionContext) -> ValidationResult:
        if ctx.services.teams is None:
            return ValidationResult(False, "Agent session is not available.")
        if not input.team_name.strip():
            return ValidationResult(False, "team_name must not be empty.")
        return ValidationResult(True)

    async def check_permissions(self, input: TeamDeleteInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Team deletion allowed.")

    async def call(self, input: TeamDeleteInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        teams = ctx.services.teams
        if teams is None:
            raise RuntimeError("Agent session is not available.")
        return ToolResult(teams.delete(input.team_name))
