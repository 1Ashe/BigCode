from __future__ import annotations

from pathlib import Path

"""The plan file of a session, stored as Markdown under the configured directory."""
from bigcode.models.ids import safe_slug


class PlanStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def get_slug(self, session_id: str) -> str:
        return safe_slug(session_id)

    def get_path(self, session_id: str, agent_id: str | None = None) -> Path:
        slug = self.get_slug(session_id)
        if agent_id:
            slug = f"{slug}-agent-{safe_slug(agent_id)}"
        return self.root / f"{slug}.md"

    def ensure(self, session_id: str) -> Path:
        path = self.get_path(session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def read(self, session_id: str, agent_id: str | None = None) -> str | None:
        path = self.get_path(session_id, agent_id)
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8")

    def write(self, session_id: str, content: str, agent_id: str | None = None) -> Path:
        path = self.get_path(session_id, agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def clear_slug(self, session_id: str) -> None:
        path = self.get_path(session_id)
        if path.exists():
            path.unlink()

