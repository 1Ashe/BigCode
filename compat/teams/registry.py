"""Legacy path for ``bigcode.coding.teams.registry``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.teams.registry")
