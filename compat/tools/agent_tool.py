"""Legacy path for ``bigcode.coding.tools.agent_tool``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.agent_tool")
