"""Legacy path for the hook configuration loader."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.config.hook_loader")
