"""Legacy path for ``bigcode.coding.hooks.events``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.hooks.events")
