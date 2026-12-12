"""Legacy path for ``bigcode.models.ids``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.models.ids")
