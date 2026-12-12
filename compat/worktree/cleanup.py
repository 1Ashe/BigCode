"""Legacy path for ``bigcode.connections.git.cleanup``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.git.cleanup")
