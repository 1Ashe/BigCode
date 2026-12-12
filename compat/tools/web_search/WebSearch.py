"""Legacy path for ``bigcode.coding.tools.web_search.WebSearch``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.web_search.WebSearch")
