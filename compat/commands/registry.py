"""Legacy path for ``bigcode.modes.commands.registry``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.modes.commands.registry")
