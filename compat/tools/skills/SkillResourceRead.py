"""Legacy path for ``bigcode.coding.tools.skills.SkillResourceRead``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.skills.SkillResourceRead")
