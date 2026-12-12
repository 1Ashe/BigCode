"""Legacy path for ``bigcode.connections.config.loader``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.config.loader")
