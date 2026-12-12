from __future__ import annotations

from bigcode.modes.commands.registry import CommandRegistry

from .core import ALL_COMMANDS, build_skill_command
from .worktree import create_worktree_command


def register_all_commands(registry: CommandRegistry) -> None:
    for command in ALL_COMMANDS:
        registry.register_sync(command)
    registry.register_sync(create_worktree_command())


def register_skill_commands(registry: CommandRegistry, skills: list[tuple[str, str]]) -> list[str]:
    added: list[str] = []
    for name, description in skills:
        if registry.find(name) is not None:
            continue
        registry.register_sync(build_skill_command(name, description))
        added.append(name)
    return added
