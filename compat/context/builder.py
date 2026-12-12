"""Legacy path for ``bigcode.coding.context.builder``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.context.builder")
