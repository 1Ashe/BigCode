"""Legacy path for ``bigcode.connections.mcp.client``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.mcp.client")
