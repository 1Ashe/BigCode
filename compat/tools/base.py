"""Legacy path for ``bigcode.coding.tools.base``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.base")
