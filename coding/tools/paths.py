from __future__ import annotations

from pathlib import Path

from bigcode.coding.ports import ResolvedPath

__all__ = ["ResolvedPath", "workspace_root_for"]


def workspace_root_for(path: Path, roots: list[Path]) -> Path | None:
    for root in roots:
        try:
            path.relative_to(root)
            return root
        except ValueError:
            continue
    return None
