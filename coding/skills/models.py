from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class SkillDefinition:
    name: str
    root: Path
    skill_md: Path
    description: str
    prompt_body: str
    allowed_tools: list[str] = field(default_factory=list)
    mode: Literal["inline", "fork"] = "inline"
    context: Literal["full", "recent", "none"] = "full"
    model: str | None = None
    is_directory: bool = True
    resources: list[str] = field(default_factory=list)
    source: str = "skill"
    plugin_name: str | None = None


SkillLoadStatus = Literal["enabled", "disabled", "failed"]


@dataclass(frozen=True)
class SkillLoadReport:
    name: str
    status: SkillLoadStatus
    source: str
    path: str
    reason: str = ""
    plugin_name: str | None = None
