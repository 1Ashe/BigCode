"""Legacy path for ``bigcode.coding.tools.send_message``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.send_message")
