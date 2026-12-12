from __future__ import annotations

import shlex

from bigcode.modes.command_actions import create_worktree, enter_worktree, exit_worktree
from bigcode.modes.commands.registry import Command, CommandContext, CommandType
from bigcode.coding.worktree import WorktreeError


def create_worktree_command() -> Command:
    async def handle(ctx: CommandContext) -> bool:
        manager = getattr(ctx.session, "worktree_manager", None)
        if manager is None:
            ctx.ui.print("Worktree manager is unavailable.")
            return False
        parts = _split_args(ctx.args)
        if not parts:
            ctx.ui.print(
                "Usage:\n"
                "  /worktree create <name> [base]\n"
                "  /worktree list\n"
                "  /worktree enter <name>\n"
                "  /worktree exit [--remove] [--discard]\n"
                "  /worktree status"
            )
            return False
        subcommand, rest = parts[0], parts[1:]
        if subcommand == "create":
            await _handle_create(ctx, rest)
        elif subcommand == "list":
            _handle_list(ctx)
        elif subcommand == "enter":
            await _handle_enter(ctx, rest)
        elif subcommand == "exit":
            await _handle_exit(ctx, rest)
        elif subcommand == "status":
            _handle_status(ctx)
        else:
            ctx.ui.print(f"Unknown worktree subcommand: {subcommand}")
        return False

    return Command(
        name="worktree",
        aliases=["wt"],
        description="Manage Git worktrees",
        usage="/worktree <create|list|enter|exit|status>",
        type=CommandType.LOCAL,
        handler=handle,
    )


async def _handle_create(ctx: CommandContext, args: list[str]) -> None:
    if not args:
        ctx.ui.print("Usage: /worktree create <name> [base]")
        return
    name = args[0]
    base = args[1] if len(args) > 1 else "HEAD"
    try:
        wt = await create_worktree(ctx.session, name, base)
        ctx.ui.print(f"Created and entered worktree: {name}\nPath: {wt.path}\nBranch: {wt.branch}\nBased on: {base}")
    except Exception as exc:
        ctx.ui.print(f"Failed to create worktree: {exc}")


def _handle_list(ctx: CommandContext) -> None:
    manager = ctx.session.worktree_manager
    worktrees = manager.list_worktrees()
    if not worktrees:
        ctx.ui.print("No active worktrees.")
        return
    current = manager.get_current_session()
    lines = ["Active worktrees:"]
    for wt in worktrees:
        marker = " <- current" if current and current.worktree_name == wt.name else ""
        lines.append(f"- {wt.name}{marker}\n  path: {wt.path}\n  branch: {wt.branch}\n  created: {wt.created:%Y-%m-%d %H:%M:%S}")
    ctx.ui.print("\n".join(lines))


async def _handle_enter(ctx: CommandContext, args: list[str]) -> None:
    if not args:
        ctx.ui.print("Usage: /worktree enter <name>")
        return
    name = args[0]
    try:
        session = await enter_worktree(ctx.session, name)
        ctx.ui.print(f"Entered worktree: {name}\nPath: {session.worktree_path}")
    except Exception as exc:
        ctx.ui.print(f"Failed to enter worktree: {exc}")


async def _handle_exit(ctx: CommandContext, args: list[str]) -> None:
    remove = "--remove" in args
    try:
        session = await exit_worktree(ctx.session, remove=remove, discard="--discard" in args)
        if session is None:
            ctx.ui.print("Not currently in a worktree.")
            return
        suffix = " and removed it" if remove else ""
        ctx.ui.print(f"Exited worktree: {session.worktree_name}{suffix}")
    except WorktreeError as exc:
        ctx.ui.print(f"Failed to exit worktree: {exc}")


def _handle_status(ctx: CommandContext) -> None:
    session = ctx.session.worktree_manager.get_current_session()
    if session is None:
        ctx.ui.print("Not currently in a worktree.")
        return
    ctx.ui.print(
        "Worktree session:\n"
        f"  name: {session.worktree_name}\n"
        f"  path: {session.worktree_path}\n"
        f"  original cwd: {session.original_cwd}\n"
        f"  original branch: {session.original_branch}"
    )


def _split_args(args: str) -> list[str]:
    try:
        return shlex.split(args)
    except ValueError:
        return args.split()
