"""Legacy path for skill loading; without a reader it reads the local disk."""
from bigcode.coding.skills.loader import *  # noqa: F401,F403
from bigcode.coding.skills import loader as _current


def _local_reader():
    from bigcode.connections.fs import LocalFileReader

    return LocalFileReader()


def load_skills(roots, *, include_builtin=True, plugin_skills=None, reader=None):
    if reader is None:
        reader = _local_reader()
    return _current.load_skills(roots, include_builtin=include_builtin, plugin_skills=plugin_skills, reader=reader)
