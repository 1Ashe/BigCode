"""Legacy path for worktree records, naming and validation."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.worktree")
