"""Legacy path for ``bigcode.coding.tools.artifacts.store``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.artifacts.store")
