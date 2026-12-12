from __future__ import annotations

from pathlib import Path

from ..base import BaseTool, PermissionDecision, ToolExecutionContext
from .models import PermissionTarget
from .safety import _inside_any, _resolve_existing_or_parent, classify_bash



_MODE_MATRIX: dict[tuple[str, str], str] = {
    ("default", "read"):     "allow",
    ("default", "write"):    "ask",
    ("default", "edit"):     "ask",
    ("default", "delete"):   "ask",
    ("default", "bash"):     "ask",
    ("default", "network"):  "ask",
    ("default", "agent"):    "ask",
    ("default", "mcp"):      "ask",
    ("default", "skill"):    "allow",
    ("default", "state"):    "allow",

    ("acceptEdits", "read"):     "allow",
    ("acceptEdits", "write"):    "allow-workspace",
    ("acceptEdits", "edit"):     "allow-workspace",
    ("acceptEdits", "delete"):   "ask",
    ("acceptEdits", "bash"):     "ask",
    ("acceptEdits", "network"):  "ask",
    ("acceptEdits", "agent"):    "ask",
    ("acceptEdits", "mcp"):      "ask",
    ("acceptEdits", "skill"):    "allow",
    ("acceptEdits", "state"):    "allow",

    ("plan", "read"):     "allow-workspace",
    ("plan", "write"):    "ask",
    ("plan", "edit"):     "ask",
    ("plan", "delete"):   "ask",
    ("plan", "bash"):     "ask",
    ("plan", "network"):  "ask",
    ("plan", "agent"):    "ask",
    ("plan", "mcp"):      "ask",
    ("plan", "skill"):    "allow",
    ("plan", "state"):    "allow",

    ("dontAsk", "read"):     "allow",
    ("dontAsk", "write"):    "ask",
    ("dontAsk", "edit"):     "ask",
    ("dontAsk", "delete"):   "ask",
    ("dontAsk", "bash"):     "ask",
    ("dontAsk", "network"):  "ask",
    ("dontAsk", "agent"):    "ask",
    ("dontAsk", "mcp"):      "ask",
    ("dontAsk", "skill"):    "allow",
    ("dontAsk", "state"):    "allow",

    ("bypassPermissions", "read"):     "allow",
    ("bypassPermissions", "write"):    "ask",
    ("bypassPermissions", "edit"):     "ask",
    ("bypassPermissions", "delete"):   "ask",
    ("bypassPermissions", "bash"):     "ask",
    ("bypassPermissions", "network"):  "ask",
    ("bypassPermissions", "agent"):    "ask",
    ("bypassPermissions", "mcp"):      "ask",
    ("bypassPermissions", "skill"):    "allow",
    ("bypassPermissions", "state"):    "allow",

    ("auto", "read"):     "allow",
    ("auto", "write"):    "allow",
    ("auto", "edit"):     "allow",
    ("auto", "delete"):   "allow",
    ("auto", "bash"):     "allow",
    ("auto", "network"):  "allow",
    ("auto", "agent"):    "allow",
    ("auto", "mcp"):      "allow",
    ("auto", "skill"):    "allow",
    ("auto", "state"):    "allow",
}


def _apply_generic_defaults(
    decision: PermissionDecision,
    tool: BaseTool,
    target: PermissionTarget,
    ctx: ToolExecutionContext,
) -> PermissionDecision:
    if decision.behavior != "passthrough":
        return decision

    mode = ctx.permission_context.mode
    category = target.category

    if mode == "plan" and _is_plan_file_write(target, ctx):
        return PermissionDecision(
            "allow", message="Plan file write allowed in Plan Mode.",
            updated_input=target.raw, decision_reason={"type": "mode"},
        )

    if category == "bash" and target.command and classify_bash(target.command) == "read":
        return PermissionDecision(
            "allow", message="Read-only Bash allowed.",
            updated_input=target.raw,
        )

    if mode == "plan" and _read_only_allowed_in_restricted_mode(tool, target, ctx):
        return PermissionDecision(
            "allow", message="Read-only tool allowed in Plan Mode.",
            updated_input=target.raw, decision_reason={"type": "mode"},
        )

    effect = _MODE_MATRIX.get((mode, category))
    if effect is None:
        return PermissionDecision(
            "deny",
            message=f"Unknown permission category {category!r}.",
            updated_input=target.raw,
        )

    if effect == "allow-workspace" and target.path is not None:
        resolved = _resolve_existing_or_parent(ctx.fs, ctx.cwd, target.path)
        if _inside_any(resolved, ctx.workspace_roots):
            effect = "allow"
        else:
            effect = "ask"

    if effect == "allow-workspace" and target.path is None:
        effect = "allow"

    if effect == "allow":
        return PermissionDecision("allow", message=f"{tool.name} allowed.", updated_input=target.raw)
    return PermissionDecision(
        "ask", message=f"{tool.name} requires permission.",
        updated_input=target.raw,
    )



def _is_plan_file_write(target: PermissionTarget, ctx: ToolExecutionContext) -> bool:

    if target.tool_name not in {"Write", "Edit"} or target.path is None:
        return False
    state = getattr(ctx, "plan_state", None)
    plan_file = getattr(state, "plan_file", None)
    if not plan_file:
        return False
    try:
        target_resolved = _resolve_existing_or_parent(ctx.fs, ctx.cwd, target.path)
        plan_resolved = _resolve_existing_or_parent(ctx.fs, ctx.cwd, Path(plan_file))
    except Exception:
        return False
    return target_resolved == plan_resolved


def _read_only_allowed_in_restricted_mode(
    tool: BaseTool | None, target: PermissionTarget, ctx: ToolExecutionContext
) -> bool:

    if target.category in {"write", "edit", "delete", "network"}:
        return False
    return _target_is_read_only(tool, target, ctx)


def _target_is_read_only(
    tool: BaseTool | None, target: PermissionTarget, ctx: ToolExecutionContext
) -> bool:
    if tool is None and ctx.tool_registry is not None:
        candidate = ctx.tool_registry.get(target.tool_name)
        if isinstance(candidate, BaseTool):
            tool = candidate
    if tool is None or target.raw is None:
        return False
    try:
        return bool(tool.is_read_only(target.raw, ctx))
    except Exception:
        return False
