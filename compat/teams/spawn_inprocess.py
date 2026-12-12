"""Legacy path for ``bigcode.coding.teams.spawn_inprocess``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.teams.spawn_inprocess")
