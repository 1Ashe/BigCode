"""Skills and agent definitions shipped with BigCode, seeded into the user's home."""
from __future__ import annotations

import importlib.resources
import logging
from pathlib import Path

from bigcode.coding.skills.parser import parse_frontmatter as parse_skill_frontmatter
from bigcode.coding.agents.parser import parse_frontmatter as parse_agent_frontmatter

log = logging.getLogger(__name__)


def ensure_default_resources(home: Path) -> None:
    _seed_default_skills(home / "skills")
    _seed_default_agents(home / "agents")


def _seed_default_skills(target_root: Path) -> None:
    try:
        builtin_root = importlib.resources.files("bigcode.connections.resources.skills")
    except (ModuleNotFoundError, TypeError) as exc:
        log.warning("Could not load built-in skills package: %s", exc)
        return

    for item in sorted(builtin_root.iterdir(), key=lambda child: child.name):
        if not item.is_dir():
            continue
        skill_md = item / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            raw = skill_md.read_text(encoding="utf-8")
            meta, _ = parse_skill_frontmatter(raw)
            name = str(meta["name"])
        except Exception as exc:
            log.warning("Skipping built-in skill %s: %s", item.name, exc)
            continue
        _write_if_missing(target_root / name / "SKILL.md", raw)


def _seed_default_agents(target_root: Path) -> None:
    try:
        builtin_root = importlib.resources.files("bigcode.connections.resources.agents")
    except (ModuleNotFoundError, TypeError) as exc:
        log.warning("Could not load built-in agents package: %s", exc)
        return

    for item in sorted(builtin_root.iterdir(), key=lambda child: child.name):
        if not item.name.endswith(".md"):
            continue
        try:
            raw = item.read_text(encoding="utf-8")
            meta, _ = parse_agent_frontmatter(raw)
            name = str(meta["name"])
        except Exception as exc:
            log.warning("Skipping built-in agent %s: %s", item.name, exc)
            continue
        if name == "Verification":
            continue
        _write_if_missing(target_root / f"{name}.md", raw)


def _write_if_missing(path: Path, content: str) -> None:
    if path.exists():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    except OSError as exc:
        log.warning("Could not seed default resource %s: %s", path, exc)
