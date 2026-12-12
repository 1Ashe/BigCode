"""Legacy path for ``bigcode.coding.context.compact``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.context.compact")
