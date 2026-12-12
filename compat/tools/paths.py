"""Legacy path for ``bigcode.coding.tools.paths``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.paths")
