"""Legacy path for ``bigcode.connections.git.changes``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.git.changes")
