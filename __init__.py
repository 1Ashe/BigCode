"""BigCode: a compact, extensible coding-agent runtime.

The repository root is the package and each top-level directory is one layer:
``models`` and ``engine`` are the generic core, ``coding`` is the agent policy,
``connections`` holds the adapters for storage, MCP, Git and processes, and
``modes`` and ``ui`` are the terminal front ends.
"""
from __future__ import annotations

import importlib.abc
import importlib.util
import sys
from pathlib import Path

__version__ = "0.1.0"

_ROOT = Path(__file__).resolve().parent


class _LegacyImportFinder(importlib.abc.MetaPathFinder):
    """Resolve module paths from before the layered layout through ``bigcode.compat``.

    It sits last on ``sys.meta_path``, so it is asked only when the current layout has no
    module of that name: a current layer such as ``bigcode.ui`` never shadows a legacy path
    beneath it, and an unknown name still raises ``ModuleNotFoundError``.
    """

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith("bigcode."):
            return None
        base = _ROOT.joinpath("compat", *fullname.split(".")[1:])
        module = base.with_name(base.name + ".py")
        for candidate, package in ((module, False), (base / "__init__.py", True)):
            if candidate.is_file():
                return importlib.util.spec_from_file_location(
                    fullname, candidate, submodule_search_locations=[str(base)] if package else None
                )
        return None


if not any(isinstance(finder, _LegacyImportFinder) for finder in sys.meta_path):
    sys.meta_path.append(_LegacyImportFinder())
