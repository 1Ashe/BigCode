"""Legacy path for the file-backed task store."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.connections.storage.tasks")
