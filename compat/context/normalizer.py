"""Legacy path for ``bigcode.coding.context.normalizer``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.context.normalizer")
