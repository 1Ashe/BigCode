"""Legacy path for ``bigcode.coding.tools.task_update``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.task_update")
