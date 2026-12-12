"""Legacy path for ``bigcode.coding.tools.enter_worktree``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.enter_worktree")
