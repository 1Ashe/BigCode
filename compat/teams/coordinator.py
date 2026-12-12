"""Legacy path for ``bigcode.coding.teams.coordinator``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.teams.coordinator")
