"""Legacy path for ``bigcode.coding.sandbox.models``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.sandbox.models")
