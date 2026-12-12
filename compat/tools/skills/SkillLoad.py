"""Legacy path for ``bigcode.coding.tools.skills.SkillLoad``."""

import importlib
import sys

sys.modules[__name__] = importlib.import_module("bigcode.coding.tools.skills.SkillLoad")
