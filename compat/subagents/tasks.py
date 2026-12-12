"""Legacy path for ``bigcode.coding.agents.tasks``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.agents.tasks")
