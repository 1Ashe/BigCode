"""Legacy path for ``bigcode.coding.context.attachments``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.context.attachments")
