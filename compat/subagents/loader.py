"""Legacy path for the agent loader; without a reader it reads the local disk."""
from bigcode.coding.agents.loader import *  # noqa: F401,F403
from bigcode.coding.agents.loader import AgentLoader as _AgentLoader


class AgentLoader(_AgentLoader):
    def __init__(self, work_dir, enable_verification=False, agent_roots=None, plugin_agents=None, reader=None):
        if reader is None:
            from bigcode.connections.fs import LocalFileReader

            reader = LocalFileReader()
        super().__init__(
            work_dir, enable_verification=enable_verification, agent_roots=agent_roots,
            plugin_agents=plugin_agents, reader=reader,
        )
