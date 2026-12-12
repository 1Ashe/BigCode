"""Legacy path for ``bigcode.coding.agents.fork``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.agents.fork")
