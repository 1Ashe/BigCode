"""Legacy path for plugin types and the manifest loader."""

from bigcode.coding.plugins import *  # noqa: F401,F403
from bigcode.coding.plugins import (  # noqa: F401
    LoadedPlugin,
    PluginAgentEntry,
    PluginLoadReport,
    PluginRegistry,
    PluginSkillEntry,
)
from bigcode.connections.config.plugin_loader import load_plugins  # noqa: F401

__all__ = [
    "LoadedPlugin",
    "PluginAgentEntry",
    "PluginLoadReport",
    "PluginRegistry",
    "PluginSkillEntry",
    "load_plugins",
]
