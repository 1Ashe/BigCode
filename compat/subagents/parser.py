"""Legacy path for agent definition parsing; without a reader it reads the local disk."""
from bigcode.coding.agents.parser import *  # noqa: F401,F403
from bigcode.coding.agents import parser as _current


def _local_reader():
    from bigcode.connections.fs import LocalFileReader

    return LocalFileReader()


def parse_agent_file(path, reader=None):
    if reader is None:
        reader = _local_reader()
    return _current.parse_agent_file(path, reader)
