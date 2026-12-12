"""Legacy path for the plugin manifest loader."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.config.plugin_loader")
