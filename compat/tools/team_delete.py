"""Legacy path for ``bigcode.coding.tools.team_delete``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.team_delete")
