from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Attachment:
    type: str
    text: str
    source: str = "system"
    metadata: dict[str, Any] = field(default_factory=dict)


def wrap_system_reminder(text: str) -> str:
    return f"<system-reminder>\n{text.strip()}\n</system-reminder>"
