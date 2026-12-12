"""Legacy path for ``bigcode.modes.repl``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.modes.repl")
