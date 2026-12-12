"""Legacy path for ``bigcode.coding.hooks.models``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.hooks.models")
