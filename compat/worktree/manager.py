"""Legacy path for ``bigcode.connections.git.manager``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.git.manager")
