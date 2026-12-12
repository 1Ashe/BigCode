"""Legacy path for ``bigcode.coding.tools.permission_helpers``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.permission_helpers")
