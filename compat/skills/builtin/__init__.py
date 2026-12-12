"""Legacy path for ``bigcode.connections.resources.skills``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.resources.skills")
