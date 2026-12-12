"""Memory files under the user's home and the repository, one Markdown file per entry."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from bigcode.coding.memory import (
    ALL_MEMORY_TYPES,
    INDEX_FILENAME,
    USER_MEMORY_TYPES,
    MemoryEntry,
    parse_frontmatter,
    render_memory_file,
    title_from_description,
    truncate_index,
)
from bigcode.models.ids import safe_slug


class FileMemoryStore:
    def __init__(self, *, user_memory_dir: Path, project_memory_dir: Path) -> None:
        self.user_memory_dir = user_memory_dir
        self.project_memory_dir = project_memory_dir

    def load_index_for_prompt(self) -> str:
        chunks: list[str] = []
        user_index = self._read_index(self.user_memory_dir)
        if user_index:
            chunks.append("## User Memories\n" + user_index)
        project_index = self._read_index(self.project_memory_dir)
        if project_index:
            chunks.append("## Project Memories\n" + project_index)
        content = "\n\n".join(chunks).strip()
        if not content:
            return ""
        return truncate_index(content)

    def apply_actions(self, actions: list[dict[str, Any]]) -> None:
        touched_dirs: set[Path] = set()
        for action in actions:
            typ = str(action.get("type") or "").strip()
            if typ not in ALL_MEMORY_TYPES:
                continue
            name = safe_slug(str(action.get("name") or action.get("title") or typ), fallback=typ)
            directory = self._dir_for_type(typ)
            path = directory / f"{name}.md"
            verb = str(action.get("action") or "").strip().lower()
            if verb == "delete":
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                touched_dirs.add(directory)
                continue
            if verb not in {"create", "update"}:
                continue
            title = str(action.get("title") or action.get("description") or name).strip()
            description = str(action.get("description") or title).strip()
            body = str(action.get("body") or description).strip()
            directory.mkdir(parents=True, exist_ok=True)
            path.write_text(render_memory_file(name, typ, title, description, body), encoding="utf-8")
            touched_dirs.add(directory)

        for directory in touched_dirs:
            self._rewrite_index(directory)

    def _dir_for_type(self, typ: str) -> Path:
        return self.user_memory_dir if typ in USER_MEMORY_TYPES else self.project_memory_dir

    def memory_inventory(self) -> str:
        entries = [*self._load_entries(self.user_memory_dir), *self._load_entries(self.project_memory_dir)]
        lines = []
        for entry in entries:
            scope = "user" if entry.type in USER_MEMORY_TYPES else "project"
            lines.append(f"- scope={scope} type={entry.type} name={entry.name}: {entry.description}")
        return "\n".join(lines)

    def _rewrite_index(self, directory: Path) -> None:
        entries = self._load_entries(directory)
        index = directory / INDEX_FILENAME
        if not entries:
            try:
                index.unlink()
            except FileNotFoundError:
                pass
            return
        lines = [
            f"- [{entry.title}]({entry.path.name}) - {entry.description}"
            for entry in sorted(entries, key=lambda item: (item.type, item.name))
        ]
        directory.mkdir(parents=True, exist_ok=True)
        index.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")

    def _read_index(self, directory: Path) -> str:
        path = directory / INDEX_FILENAME
        try:
            return path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return ""
        except OSError:
            return ""

    def _load_entries(self, directory: Path) -> list[MemoryEntry]:
        if not directory.exists():
            return []
        entries: list[MemoryEntry] = []
        for path in sorted(directory.glob("*.md")):
            if path.name == INDEX_FILENAME:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            meta, body = parse_frontmatter(text)
            name = safe_slug(str(meta.get("name") or path.stem), fallback=path.stem)
            typ = str(meta.get("type") or "").strip()
            if typ not in ALL_MEMORY_TYPES:
                continue
            description = str(meta.get("description") or "").strip()
            title = str(meta.get("title") or "").strip() or title_from_description(description, name)
            entries.append(MemoryEntry(name=name, type=typ, title=title, description=description, body=body.strip(), path=path))
        return entries


def open_memory_store(config: Any) -> FileMemoryStore:
    return FileMemoryStore(
        user_memory_dir=config.bigcode_home / "memory",
        project_memory_dir=config.repo_root / ".bigcode" / "memory",
    )
