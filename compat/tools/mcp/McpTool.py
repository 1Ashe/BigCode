"""Legacy path for ``bigcode.coding.tools.mcp.McpTool``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.mcp.McpTool")
