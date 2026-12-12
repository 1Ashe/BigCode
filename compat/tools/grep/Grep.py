"""Legacy path for ``bigcode.coding.tools.grep.Grep``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.grep.Grep")
