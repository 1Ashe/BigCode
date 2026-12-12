"""Legacy path for ``bigcode.modes.commands.parser``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.modes.commands.parser")
