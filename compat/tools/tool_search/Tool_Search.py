"""Legacy path for ``bigcode.coding.tools.tool_search.Tool_Search``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.tool_search.Tool_Search")
