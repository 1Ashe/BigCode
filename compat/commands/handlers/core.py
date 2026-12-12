"""Legacy path for ``bigcode.modes.commands.handlers.core``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.modes.commands.handlers.core")
