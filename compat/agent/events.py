"""Legacy path for ``bigcode.engine.events``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.engine.events")
