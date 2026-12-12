"""Legacy path for ``bigcode.coding.tools.runner``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.runner")
