"""Legacy path for skills; ``load_skills`` reads the local disk unless given a reader."""
from bigcode.coding.skills import *  # noqa: F401,F403
from bigcode.coding.skills import SkillRegistry  # noqa: F401
from .loader import load_skills  # noqa: F401

__all__ = [
    "SkillRegistry",
    "load_skills",
]
