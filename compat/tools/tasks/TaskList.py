"""Legacy path for the TaskList tool."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.task_list")
