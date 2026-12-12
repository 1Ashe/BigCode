"""Legacy path for ``bigcode.bootstrap``, which provides the default-wired session."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.bootstrap")
