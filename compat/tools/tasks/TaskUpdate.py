"""Legacy path for the TaskUpdate tool."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.task_update")
