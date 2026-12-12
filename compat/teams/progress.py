"""Legacy path for ``bigcode.coding.teams.progress``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.teams.progress")
