"""Legacy path for ``bigcode.coding.tools.permissions.helpers``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.permissions.helpers")
