"""Legacy path for ``bigcode.coding.tools.edit.Edit``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.edit.Edit")
