"""Legacy path for ``bigcode.coding.plan.store``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.plan.store")
