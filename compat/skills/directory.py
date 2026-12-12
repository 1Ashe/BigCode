"""Legacy path for skill tool registration; without a reader it reads the local disk."""
from bigcode.coding.skills.directory import *  # noqa: F401,F403
from bigcode.coding.skills import directory as _current


def _local_reader():
    from bigcode.connections.fs import LocalFileReader

    return LocalFileReader()


def register_skill_tools(skill, registry, reader=None):
    if reader is None:
        reader = _local_reader()
    return _current.register_skill_tools(skill, registry, reader)
