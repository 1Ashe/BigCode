from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy


class ExitPlanModeInput(BaseModel):
    allowed_prompts: list[dict] | None = Field(
        default=None,
        description=(
            "Reserved for future semantic permission rules. BigCode currently reports these as unsupported "
            "and does not grant permissions from them."
        ),
    )


class ExitPlanModeTool(BaseTool[ExitPlanModeInput, dict]):
    name = "ExitPlanMode"
    description = (
        "Submit the current plan for user approval and leave Plan Mode only if approved. Use this after the "
        "plan file is decision-complete. In non-interactive sessions it returns requires_approval with the plan "
        "instead of prompting. Do not pass allowed_prompts expecting permissions to be granted; this BigCode "
        "version reports them as unsupported."
    )
    input_model = ExitPlanModeInput
    permission_category = "state"
    state_effect = "app_state"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return ctx.plan_state is not None and ctx.plan_store is not None

    def is_concurrency_safe(self, input: ExitPlanModeInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: ExitPlanModeInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: ExitPlanModeInput, ctx: ToolExecutionContext) -> ValidationResult:
        if ctx.plan_state is None or ctx.plan_store is None or not ctx.plan_state.active:
            return ValidationResult(False, "ExitPlanMode requires active Plan Mode.")
        plan = ctx.plan_store.read(ctx.session_id) or ""
        if not plan.strip():
            return ValidationResult(False, "Plan file is empty; write a plan before exiting.")
        return ValidationResult(True)

    async def check_permissions(self, input: ExitPlanModeInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Plan approval request allowed.")

    async def call(self, input: ExitPlanModeInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        if ctx.plan_state is None or ctx.plan_store is None or not ctx.plan_state.active:
            raise RuntimeError("ExitPlanMode requires active Plan Mode.")
        plan = ctx.plan_store.read(ctx.session_id) or ""
        if not plan.strip():
            raise RuntimeError("Plan file is empty; write a plan before exiting.")
        plan_file = ctx.plan_state.plan_file or str(ctx.plan_store.get_path(ctx.session_id))
        unsupported_allowed_prompts = bool(input.allowed_prompts)
        if ctx.is_non_interactive_session or (ctx.plan_approval_callback is None and ctx.approval_callback is None):
            return ToolResult({
                "requires_approval": True,
                "plan": plan,
                "plan_file": plan_file,
                "unsupported_allowed_prompts": unsupported_allowed_prompts,
            })
        approved, feedback = await _request_plan_approval(plan, plan_file, ctx)
        if not approved:
            ctx.force_turn_end = True
            return ToolResult({
                "approved": False,
                "active": True,
                "plan_file": plan_file,
                "feedback": feedback,
                "unsupported_allowed_prompts": unsupported_allowed_prompts,
            })
        restored_mode = ctx.plan_state.pre_plan_permission_mode or "default"
        ctx.plan_state.approved_plan = plan
        ctx.plan_state.active = False
        ctx.plan_state.has_exited_plan_mode = True
        ctx.plan_state.needs_exit_attachment = True
        ctx.permission_context.mode = restored_mode
        return ToolResult({
            "approved": True,
            "active": False,
            "approved_plan": plan,
            "plan_file": plan_file,
            "restored_permission_mode": restored_mode,
            "unsupported_allowed_prompts": unsupported_allowed_prompts,
        })


async def _request_plan_approval(plan: str, plan_file: str, ctx: ToolExecutionContext) -> tuple[bool, str]:
    if ctx.plan_approval_callback is not None:
        decision = await ctx.plan_approval_callback(plan, plan_file)
        return _coerce_plan_approval_decision(decision)
    assert ctx.approval_callback is not None
    return bool(await ctx.approval_callback(_format_plan_approval_prompt(plan, plan_file))), ""


def _coerce_plan_approval_decision(decision: Any) -> tuple[bool, str]:
    if isinstance(decision, dict):
        return bool(decision.get("approved")), str(decision.get("feedback") or "")
    return bool(decision), ""


def _format_plan_approval_prompt(plan: str, plan_file: str) -> str:
    return f"\n--- Plan Approval Request ---\nPlan file: {plan_file}\n{plan}\n--- End Plan ---\nApprove this plan?"
