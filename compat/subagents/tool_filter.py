"""Legacy path for ``bigcode.coding.agents.tool_filter``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.agents.tool_filter")
