"""Legacy path for the memory manager and its extraction helpers."""

from typing import Any

from bigcode.coding.memory import *  # noqa: F401,F403
from bigcode.connections.storage.memory import open_memory_store


class MemoryManager(MemoryManager):  # noqa: F401
    """The legacy entry point, which derived the memory directories from configuration."""

    @classmethod
    def for_config(cls, config: Any) -> "MemoryManager":
        return cls(open_memory_store(config))
