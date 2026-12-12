"""Legacy path for the hook engine; without adapters it runs commands and HTTP locally."""
from bigcode.coding.hooks.engine import *  # noqa: F401,F403
from bigcode.coding.hooks.engine import HookEngine as _HookEngine


class HookEngine(_HookEngine):
    def __init__(self, hooks=None, *, runner=None, http=None):
        if runner is None:
            from bigcode.connections.process.local import LocalProcessRunner

            runner = LocalProcessRunner()
        if http is None:
            from bigcode.connections.http import HttpxOperations

            http = HttpxOperations()
        super().__init__(hooks, runner=runner, http=http)
