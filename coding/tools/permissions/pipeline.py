from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from ..base import BaseTool, PermissionDecision, ToolExecutionContext
from .models import PermissionTarget
from .modes import _apply_generic_defaults
from .rules import RuleEngine, _decision_from_rule, _is_unrelaxable
from .safety import check_safety_for_target



def _engine_from_context(ctx: ToolExecutionContext) -> RuleEngine:
    return RuleEngine(
        allow_rules=ctx.permission_context.always_allow,
        deny_rules=ctx.permission_context.always_deny,
        ask_rules=ctx.permission_context.always_ask,
    )



async def decide_permission(
    tool: BaseTool,
    input_model: BaseModel,
    ctx: ToolExecutionContext,
) -> PermissionDecision:

    target = build_permission_target(tool, input_model)
    if ctx.permission_context.mode == "auto":
        return PermissionDecision(
            "allow",
            message="Allowed by auto mode.",
            updated_input=input_model,
            decision_reason={"type": "mode"},
        )
    engine = _engine_from_context(ctx)

    whole_rule = engine.match_tool(target, "deny")
    if whole_rule:
        return _decision_from_rule(whole_rule, "deny", "Denied by explicit tool rule.")

    whole_rule = engine.match_tool(target, "ask")
    if whole_rule:
        return _decision_from_rule(whole_rule, "ask", "Permission required by explicit tool rule.")

    tool_decision = await tool.check_permissions(input_model, ctx)
    if tool_decision.updated_input is None:
        tool_decision.updated_input = input_model

    if tool_decision.behavior == "passthrough":
        decision = _apply_generic_defaults(tool_decision, tool, target, ctx)
    else:
        decision = tool_decision

    if ctx.permission_context.mode == "dontAsk" and decision.behavior == "ask":
        if decision.reason == "bash-unknown" and decision.reason_type == "safetyCheck":
            return PermissionDecision(
                "allow",
                message="Allowed by dontAsk mode (unknown Bash command).",
                updated_input=input_model,
                decision_reason={"type": "mode"},
            )

    if _is_unrelaxable(decision):
        return decision

    if ctx.permission_context.mode == "dontAsk":
        return PermissionDecision(
            "allow",
            message="Allowed by dontAsk mode without prompting.",
            updated_input=input_model,
            decision_reason={"type": "mode"},
        )

    if ctx.permission_context.mode == "bypassPermissions":
        return PermissionDecision(
            "allow", message="Allowed by bypassPermissions mode.",
            updated_input=input_model, decision_reason={"type": "mode"},
        )

    whole_rule = engine.match_tool(target, "allow")
    if whole_rule:
        return _decision_from_rule(whole_rule, "allow", "Allowed by explicit tool rule.")

    if decision.behavior == "allow":
        return decision
    if decision.behavior == "ask":
        return decision
    if decision.behavior == "passthrough":
        return PermissionDecision(
            "ask",
            message=f"{tool.name} requires permission.",
            updated_input=input_model,
            decision_reason={"type": "ordinary"},
        )
    return decision



def build_permission_target(tool: BaseTool, input_model: BaseModel) -> PermissionTarget:

    data = input_model.model_dump()
    path_value = data.get("file_path") or data.get("path")
    return PermissionTarget(
        tool_name=tool.name,
        category=tool.permission_category,
        path=Path(path_value) if path_value else None,
        command=data.get("command") or data.get("subagent_type"),
        network_url=data.get("url"),
        raw=input_model,
    )



def check_content_policy(
    target: PermissionTarget, ctx: ToolExecutionContext
) -> PermissionDecision | None:

    engine = _engine_from_context(ctx)

    rule = engine.match_content(target, "deny")
    if rule:
        return _decision_from_rule(rule, "deny", "Denied by explicit content rule.")

    safety = check_safety_for_target(target, ctx)
    if safety:
        return safety

    rule = engine.match_content(target, "ask")
    if rule:
        return _decision_from_rule(rule, "ask", "Permission required by explicit content rule.")

    rule = engine.match_content(target, "allow")
    if rule:
        return _decision_from_rule(rule, "allow", "Allowed by explicit content rule.")

    return None



def check_mode_policy_for_target(
    target: PermissionTarget,
    ctx: ToolExecutionContext,
    tool: BaseTool | None = None,
) -> PermissionDecision | None:

    if ctx.permission_context.mode == "plan":
        from .modes import _is_plan_file_write
        if _is_plan_file_write(target, ctx):
            return PermissionDecision(
                "allow",
                message="Plan file write allowed in Plan Mode.",
                updated_input=target.raw,
                decision_reason={"type": "mode"},
            )
        if target.tool_name in {"PlanShow", "AskUserQuestion", "ExitPlanMode"}:
            return PermissionDecision(
                "allow",
                message=f"{target.tool_name} allowed in Plan Mode.",
                updated_input=target.raw,
                decision_reason={"type": "mode"},
            )
        if target.category == "state":
            try:
                is_read_only = bool(tool.is_read_only(target.raw, ctx)) if tool is not None and target.raw is not None else False
            except Exception:
                is_read_only = False
            if not is_read_only:
                return PermissionDecision(
                    "deny",
                    message=f"{target.tool_name} is not allowed in Plan Mode.",
                    updated_input=target.raw,
                    decision_reason={"type": "mode"},
                )
    return None
