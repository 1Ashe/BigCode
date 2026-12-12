"""Legacy path for ``bigcode.coding.tools.exit_worktree``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.exit_worktree")
