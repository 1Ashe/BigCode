"""Legacy path for ``bigcode.coding.plan.mode``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.plan.mode")
