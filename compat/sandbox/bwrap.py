"""Legacy path for the bubblewrap implementation."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.process.sandbox")
