"""Legacy path for ``bigcode.coding.tools.web_fetch.WebFetch``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.web_fetch.WebFetch")
