"""Legacy path for hook types, the engine and the configuration loader."""

from bigcode.coding.hooks import *  # noqa: F401,F403
from bigcode.coding.hooks import Action, ActionResult, Hook, HookContext, HookEngine, HookNotification, LifecycleEvent, ToolRejectedError  # noqa: F401
from bigcode.connections.config.hook_loader import HookConfigError, load_hooks  # noqa: F401
from .engine import HookEngine  # noqa: F401  (the legacy constructor)

__all__ = [
    "Action",
    "ActionResult",
    "Hook",
    "HookConfigError",
    "HookContext",
    "HookEngine",
    "HookNotification",
    "LifecycleEvent",
    "ToolRejectedError",
    "load_hooks",
]
