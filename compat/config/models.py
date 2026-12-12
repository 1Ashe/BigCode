"""Legacy path for ``bigcode.coding.config``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.config")
