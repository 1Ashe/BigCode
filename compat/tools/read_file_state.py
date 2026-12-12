"""Legacy path for ``bigcode.coding.tools.read_file_state``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.read_file_state")
