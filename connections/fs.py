"""Read-only access to configuration and resource files on the local disk."""
from __future__ import annotations

import importlib
import importlib.resources
import hashlib
import importlib.util
import os
from pathlib import Path
from typing import Any

from bigcode.coding.ports import FileReader, ResolvedPath
from bigcode.coding.tools.paths import workspace_root_for
from bigcode.connections.storage.jsonio import read_json_file


class LocalFileReader(FileReader):
    def exists(self, path: Path) -> bool:
        return path.exists()

    def is_file(self, path: Path) -> bool:
        return path.is_file()

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def read_text(self, path: Path, *, errors: str = "strict") -> str:
        return path.read_text(encoding="utf-8", errors=errors)

    def read_json(self, path: Path) -> tuple[dict[str, Any] | None, str | None]:
        return read_json_file(path)

    def list_dir(self, path: Path) -> list[Path]:
        return list(path.iterdir())

    def glob(self, path: Path, pattern: str) -> list[Path]:
        return list(path.glob(pattern))

    def resolve(self, path: Path, *, strict: bool = False) -> Path:
        return path.resolve(strict=strict)

    def load_module(self, path: Path, name: str) -> Any:
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def builtin_skills(self) -> list[tuple[str, Path]]:
        root = importlib.resources.files("bigcode.connections.resources.skills")
        entries = []
        for item in sorted(root.iterdir(), key=lambda child: child.name):
            skill_md = item / "SKILL.md"
            if item.is_dir() and skill_md.is_file():
                entries.append((item.name, Path(str(item))))
        return entries

    def builtin_agents(self) -> list[tuple[str, Path]]:
        root = importlib.resources.files("bigcode.connections.resources.agents")
        return sorted(
            (item.name, Path(str(item))) for item in root.iterdir() if item.name.endswith(".md")
        )


class LocalFileOperations:
    """Resolves and reads workspace files, and writes atomically through a temporary file."""

    def resolve(self, requested: str | Path, cwd: Path, workspace_roots: list[Path], *, must_exist: bool = False) -> ResolvedPath:
        req = Path(requested)
        candidate = req if req.is_absolute() else cwd / req
        if candidate.exists():
            resolved = candidate.resolve(strict=True)
            parent_resolved = resolved.parent
            exists = True
        else:
            if must_exist:
                raise FileNotFoundError(str(candidate))
            # Write creates missing parent directories, so the parent may not exist yet.
            parent_resolved = candidate.parent.resolve(strict=False)
            resolved = parent_resolved / candidate.name
            exists = False
        root = workspace_root_for(resolved, workspace_roots)
        lexical_root = workspace_root_for(candidate.resolve(strict=False), workspace_roots)
        return ResolvedPath(
            requested=req,
            resolved=resolved,
            exists=exists,
            parent_resolved=parent_resolved,
            inside_workspace=root is not None,
            workspace_root=root,
            is_symlink_escape=lexical_root is not None and root is None,
        )

    def resolve_strict(self, path: Path) -> Path:
        return path.resolve(strict=True)

    def exists(self, path: Path) -> bool:
        return path.exists()

    def is_file(self, path: Path) -> bool:
        return path.is_file()

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def stat(self, path: Path) -> "os.stat_result":
        return path.stat()

    def read_text(self, path: Path, *, errors: str = "strict") -> str:
        return path.read_text(encoding="utf-8", errors=errors)

    def sha256(self, path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def write_text(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)

    def glob(self, base: Path, pattern: str) -> list[Path]:
        return list(base.glob(pattern))

    def rglob(self, base: Path, pattern: str) -> list[Path]:
        return list(base.rglob(pattern))
