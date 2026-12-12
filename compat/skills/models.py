"""Legacy path for ``bigcode.coding.skills.models``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.skills.models")
