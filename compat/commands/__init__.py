"""Legacy path for ``bigcode.modes.commands``: its names, with submodules resolved through this package."""

from bigcode.modes.commands import *  # noqa: F401,F403

__all__ = [
    "Command",
    "CommandContext",
    "CommandHandler",
    "CommandRegistry",
    "CommandType",
    "complete",
    "parse_command",
]
