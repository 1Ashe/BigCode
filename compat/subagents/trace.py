"""Legacy path for ``bigcode.coding.agents.trace``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.agents.trace")
