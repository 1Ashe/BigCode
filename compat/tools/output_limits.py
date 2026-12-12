"""Legacy path for ``bigcode.coding.tools.output_limits``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.output_limits")
