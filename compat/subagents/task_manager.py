"""Legacy path for ``bigcode.coding.agents.task_manager``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.agents.task_manager")
