"""Legacy path for ``bigcode.engine.gateway``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.engine.gateway")
