"""Legacy path for the memory manager."""

from bigcode.coding.memory import *  # noqa: F401,F403
from .auto_memory import MemoryManager  # noqa: F401  (the legacy constructor)

__all__ = [
    "MemoryManager",
]
