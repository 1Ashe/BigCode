"""Legacy path for ``bigcode.coding.teams.models``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.teams.models")
