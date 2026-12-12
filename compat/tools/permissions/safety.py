"""Legacy path for ``bigcode.coding.tools.permissions.safety``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.permissions.safety")
