"""Legacy path for ``bigcode.coding.sandbox.derive``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.sandbox.derive")
