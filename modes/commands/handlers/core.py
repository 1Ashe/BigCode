from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import Any

from bigcode.modes.command_actions import (
    PERMISSION_MODES,
    clear_active_skills,
    compact_context,
    discover_mcp,
    invoke_skill,
    prepare_plan,
    reload_skills,
    set_permission_mode,
)
from bigcode.modes.doctor import build_doctor_report, render_doctor_report

from ..registry import Command, CommandContext, CommandType


async def handle_exit(ctx: CommandContext) -> bool:
    return True


async def handle_help(ctx: CommandContext) -> bool:
    registry = ctx.repl.command_registry if ctx.repl is not None else None
    if registry is None:
        ctx.ui.print("Command registry is unavailable.")
        return False
    if ctx.args:
        command = registry.find(ctx.args)
        if command is None:
            ctx.ui.print(f"Unknown command: /{ctx.args}")
            return False
        lines = [f"/{command.name}"]
        if command.aliases:
            lines[0] += f"  (aliases: {', '.join('/' + alias for alias in command.aliases)})"
        lines.append(f"  {command.description}")
        if command.usage:
            lines.append(f"  usage: {command.usage}")
        if command.arg_prompt:
            lines.append(f"  args: {command.arg_prompt}")
        ctx.ui.print("\n".join(lines))
        return False

    lines = ["Commands:"]
    for command in registry.list_commands():
        names = "/" + command.name
        if command.aliases:
            names += ", " + ", ".join("/" + alias for alias in command.aliases)
        lines.append(f"  {names:<28} {command.description}")
    lines.append("")
    lines.append("Use /help <command> for details.")
    ctx.ui.print("\n".join(lines))
    return False


async def handle_clear(ctx: CommandContext) -> bool:
    ctx.ui.print("\033[2J\033[H", end="")
    return False


async def handle_doctor(ctx: CommandContext) -> bool:
    parts = _split_args(ctx.args)
    report = await build_doctor_report(
        getattr(ctx.session, "runtime_config", ctx.session.config),
        model_ref=ctx.session.model_ref,
        probe="--no-probe" not in parts,
        timeout=_parse_timeout(parts),
        registry=ctx.session.registry,
        skill_registry=ctx.session.skill_registry,
        mcp_manager=ctx.session.mcp_manager,
        reader=ctx.session.services.reader,
        sandbox=ctx.session.services.sandbox,
        probe_provider=ctx.session.services.probe_provider,
    )
    ctx.ui.print(render_doctor_report(report), end="")
    return False


async def handle_status(ctx: CommandContext) -> bool:
    if ctx.repl is not None:
        ctx.ui.status_table(ctx.repl.status_rows())
        return False
    ctx.ui.status_table(_status_rows(ctx.session))
    return False


async def handle_plan(ctx: CommandContext) -> bool:
    parts = _split_args(ctx.args)
    open_editor = bool(parts and parts[0] == "open")
    plan = await prepare_plan(ctx.session, read_content=not open_editor)
    if plan.entered:
        ctx.ui.print(f"Entered Plan Mode: {plan.path}")
        ctx.ui.print("Use /plan to view the plan, or /plan open to open it in your editor.")
    elif open_editor:
        ctx.ui.print(_open_plan_file(Path(plan.path)))
    else:
        ctx.ui.print("Current Plan")
        ctx.ui.print(f"Plan file: {plan.path}")
        ctx.ui.print(plan.content or "(empty)")
    if ctx.args and not open_editor:
        if ctx.repl is None:
            ctx.ui.print("Cannot submit /plan prompt without an active REPL.")
        else:
            await ctx.repl.run_turn(ctx.args, allow_escape_cancel=True)
    return False


def _open_plan_file(path: Path) -> str:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if not editor:
        return f"No EDITOR or VISUAL configured. Plan file: {path}"
    try:
        result = subprocess.run([*shlex.split(editor), str(path)], check=False)
    except FileNotFoundError:
        return f"Editor command not found: {editor}. Plan file: {path}"
    if result.returncode != 0:
        return f"Editor exited with status {result.returncode}. Plan file: {path}"
    return f"Opened plan file: {path}"


async def handle_compact(ctx: CommandContext) -> bool:
    compacted = await compact_context(ctx.session)
    ctx.ui.print(
        "Compacted context: "
        f"{compacted.tokens_before} -> {compacted.tokens_after} tokens "
        f"({compacted.utilization_after:.1%})"
    )
    return False


async def handle_session(ctx: CommandContext) -> bool:
    transcript = getattr(ctx.session, "transcript", None)
    rows = {
        "session": ctx.session.session_id,
        "model": ctx.session.model_ref,
        "cwd": getattr(ctx.session, "effective_cwd", ctx.session.config.cwd),
        "messages": len(ctx.session.messages),
        "transcript": getattr(transcript, "path", None) or getattr(transcript, "file_path", None) or "(unknown)",
        "snapshot": "enabled" if ctx.session.persist_snapshot else "disabled",
    }
    ctx.ui.status_table(rows)
    return False


async def handle_mcp(ctx: CommandContext) -> bool:
    manager = ctx.session.mcp_manager
    if ctx.args.strip() == "discover":
        await discover_mcp(ctx.session)
    rows = {
        "enabled": manager.enabled,
        "fastmcp available": manager.fastmcp_available,
        "configured servers": len(manager.servers),
        "discovered capabilities": len(manager.capabilities),
    }
    ctx.ui.status_table(rows)
    for name, server in sorted(manager.servers.items()):
        state = "enabled" if server.enabled else "disabled"
        desc = f" - {server.description}" if server.description else ""
        ctx.ui.print(f"  {name}: {state}{desc}")
    return False


async def handle_skill(ctx: CommandContext) -> bool:
    parts = _split_args(ctx.args)
    registry = ctx.session.skill_registry
    if not parts or parts[0] == "list":
        skills = sorted(registry.list(), key=lambda skill: skill.name)
        if not skills:
            ctx.ui.print("No skills loaded.")
            return False
        for skill in skills:
            ctx.ui.print(f"{skill.name}: {skill.description or '(no description)'}")
        counts = registry.status_counts()
        ctx.ui.print(f"enabled {counts['enabled']}, disabled {counts['disabled']}, failed {counts['failed']}")
        return False
    if parts[0] == "active":
        names = ctx.session.active_skill_names() if hasattr(ctx.session, "active_skill_names") else []
        if not names:
            ctx.ui.print("No active skills.")
            return False
        for name in names:
            ctx.ui.print(name)
        return False
    if parts[0] == "clear":
        clear_active_skills(ctx.session)
        ctx.ui.print("Cleared active skills.")
        return False
    if parts[0] == "reload":
        count = reload_skills(ctx.session)
        if ctx.repl is not None and hasattr(ctx.repl, "refresh_skill_commands"):
            ctx.repl.refresh_skill_commands()
        ctx.ui.print(f"Reloaded {count} skill(s).")
        return False
    if parts[0] == "info" and len(parts) >= 2:
        skill = registry.get(parts[1])
        if skill is None:
            ctx.ui.print(f"Unknown skill: {parts[1]}")
            return False
        rows = {
            "name": skill.name,
            "description": skill.description or "(none)",
            "source": skill.source,
            "path": skill.skill_md,
            "resources": len(skill.resources),
            "mode": skill.mode,
            "context": skill.context,
            "allowed tools": ", ".join(skill.allowed_tools) if skill.allowed_tools else "(all)",
        }
        if skill.plugin_name:
            rows["plugin"] = skill.plugin_name
        ctx.ui.status_table(rows)
        return False
    ctx.ui.print("Usage: /skill [list|info <name>|reload|active|clear]")
    return False


async def handle_permission(ctx: CommandContext) -> bool:
    parts = _split_args(ctx.args)
    if not parts:
        ctx.ui.print(f"permission mode: {ctx.session.permission_context.mode}")
        return False
    mode = parts[0]
    if mode not in PERMISSION_MODES:
        ctx.ui.print(f"Unknown permission mode: {mode}")
        ctx.ui.print("Valid modes: " + ", ".join(sorted(PERMISSION_MODES)))
        return False
    previous = set_permission_mode(ctx.session, mode)
    ctx.ui.print(f"permission mode: {previous} -> {mode}")
    return False


async def handle_memory(ctx: CommandContext) -> bool:
    manager = ctx.session.memory_manager
    if manager is None:
        ctx.ui.print("Memory is unavailable in this session.")
        return False
    content = manager.load_index_for_prompt()
    if not content:
        ctx.ui.print("No memories found.")
        return False
    ctx.ui.print(content)
    return False


def _status_rows(session: Any) -> dict[str, Any]:
    rows: dict[str, Any] = {
        "session": session.session_id,
        "cwd": getattr(session, "effective_cwd", session.config.cwd),
        "model": session.model_ref,
        "protocol": session.model_protocol_label(),
        "permission mode": session.permission_context.mode,
        "messages": len(session.messages),
        "loaded skills": ", ".join(sorted(session.loaded_skills)) if session.loaded_skills else "(none)",
    }
    if session.last_verification:
        rows["last verification"] = f"{session.last_verification.get('command')} (exit {session.last_verification.get('exit_code')})"
    rows["fastmcp available"] = session.mcp_manager.fastmcp_available
    return rows


def _split_args(args: str) -> list[str]:
    try:
        return shlex.split(args)
    except ValueError:
        return args.split()


def _parse_timeout(parts: list[str]) -> float:
    if "--timeout" not in parts:
        return 10.0
    idx = parts.index("--timeout")
    try:
        return float(parts[idx + 1])
    except (IndexError, ValueError):
        return 10.0


EXIT_COMMAND = Command(
    name="exit",
    aliases=["quit", "q"],
    description="Exit the REPL",
    usage="/exit",
    type=CommandType.EXIT,
    handler=handle_exit,
)

HELP_COMMAND = Command(
    name="help",
    aliases=["h", "?"],
    description="Show slash command help",
    usage="/help [command]",
    type=CommandType.LOCAL,
    handler=handle_help,
)

CLEAR_COMMAND = Command(
    name="clear",
    aliases=["cls"],
    description="Clear the terminal screen",
    usage="/clear",
    type=CommandType.LOCAL_UI,
    handler=handle_clear,
)

DOCTOR_COMMAND = Command(
    name="doctor",
    aliases=["diag"],
    description="Run configuration and environment diagnostics",
    usage="/doctor [--no-probe] [--timeout seconds]",
    type=CommandType.LOCAL,
    handler=handle_doctor,
)

STATUS_COMMAND = Command(
    name="status",
    aliases=["s"],
    description="Show current session status",
    usage="/status",
    type=CommandType.LOCAL,
    handler=handle_status,
)

PLAN_COMMAND = Command(
    name="plan",
    aliases=["p"],
    description="Enter Plan Mode or show the active plan",
    usage="/plan [prompt]",
    type=CommandType.LOCAL_UI,
    handler=handle_plan,
)

COMPACT_COMMAND = Command(
    name="compact",
    aliases=["c"],
    description="Compact conversation context",
    usage="/compact",
    type=CommandType.LOCAL,
    handler=handle_compact,
)

SESSION_COMMAND = Command(
    name="session",
    aliases=["sess"],
    description="Show session details",
    usage="/session",
    type=CommandType.LOCAL,
    handler=handle_session,
)

MCP_COMMAND = Command(
    name="mcp",
    description="Show MCP server status",
    usage="/mcp [discover]",
    type=CommandType.LOCAL,
    handler=handle_mcp,
)

SKILL_COMMAND = Command(
    name="skill",
    aliases=["skills"],
    description="List, inspect, reload, or clear skills",
    usage="/skill [list|info <name>|reload|active|clear]",
    type=CommandType.LOCAL,
    handler=handle_skill,
)


def build_skill_command(skill_name: str, skill_desc: str) -> Command:
    async def handle(ctx: CommandContext) -> bool:
        result = await invoke_skill(ctx.session, skill_name, ctx.args)
        mode = result.get("mode")
        if mode == "fork" and result.get("result"):
            ctx.ui.print(str(result["result"]))
            return False
        if ctx.args.strip() and ctx.repl is not None:
            await ctx.repl.run_turn(ctx.args, allow_escape_cancel=True)
            return False
        tools_registered = result.get("tools_registered") or []
        if tools_registered:
            ctx.ui.print(f"skill({skill_name}) activated; registered tools: {', '.join(tools_registered)}")
        else:
            ctx.ui.print(f"skill({skill_name}) activated")
        return False

    return Command(
        name=skill_name,
        description=f"{skill_desc} [skill]",
        usage=f"/{skill_name} [args]",
        type=CommandType.LOCAL_UI,
        handler=handle,
    )

PERMISSION_COMMAND = Command(
    name="permission",
    aliases=["perm"],
    description="Show or set the current permission mode",
    usage="/permission [mode]",
    arg_prompt="mode is one of default, acceptEdits, plan, bypassPermissions, dontAsk, auto",
    type=CommandType.LOCAL,
    handler=handle_permission,
)

MEMORY_COMMAND = Command(
    name="memory",
    aliases=["mem"],
    description="Show loaded memory index",
    usage="/memory",
    type=CommandType.LOCAL,
    handler=handle_memory,
)

ALL_COMMANDS = [
    HELP_COMMAND,
    EXIT_COMMAND,
    CLEAR_COMMAND,
    DOCTOR_COMMAND,
    STATUS_COMMAND,
    PLAN_COMMAND,
    COMPACT_COMMAND,
    SESSION_COMMAND,
    MCP_COMMAND,
    SKILL_COMMAND,
    PERMISSION_COMMAND,
    MEMORY_COMMAND,
]
