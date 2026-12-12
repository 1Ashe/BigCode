"""Legacy path for ``bigcode.connections.config``: its names, with submodules resolved through this package."""

from bigcode.connections.config import *  # noqa: F401,F403

__all__ = [
    "CompactConfig",
    "ModelCapabilities",
    "ModelProtocol",
    "ResolvedModel",
    "RuntimeConfig",
    "load_runtime_config",
]
