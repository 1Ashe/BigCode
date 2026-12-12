"""Legacy path for ``bigcode.coding.tools.bash.Bash``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.bash.Bash")
