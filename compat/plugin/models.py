"""Legacy path for plugin types."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.plugins")
