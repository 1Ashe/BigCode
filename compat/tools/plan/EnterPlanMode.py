"""Legacy path for ``bigcode.coding.tools.plan.EnterPlanMode``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.plan.EnterPlanMode")
