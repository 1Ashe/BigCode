"""Legacy path for SKILL.md parsing; without a reader it reads the local disk."""
from bigcode.coding.skills.parser import *  # noqa: F401,F403
from bigcode.coding.skills import parser as _current


def _local_reader():
    from bigcode.connections.fs import LocalFileReader

    return LocalFileReader()


def parse_skill_file(path, *, source, plugin_name=None, name_override=None, description_override=None, reader=None):
    if reader is None:
        reader = _local_reader()
    return _current.parse_skill_file(
        path, source=source, plugin_name=plugin_name, name_override=name_override,
        description_override=description_override, reader=reader,
    )
