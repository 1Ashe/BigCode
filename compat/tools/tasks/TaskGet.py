"""Legacy path for the TaskGet tool."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.task_get")
