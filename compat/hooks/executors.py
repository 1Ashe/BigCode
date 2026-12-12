"""Legacy path for ``bigcode.coding.hooks.executors``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.hooks.executors")
