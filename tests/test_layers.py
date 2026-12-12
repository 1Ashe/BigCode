"""Layer rules for the flat layout, checked from the import statements themselves.

The repository root is the ``bigcode`` package and each directory is one layer::

    cli.py -> bootstrap.py           composition root
    modes/ -> coding/ + ui/          REPL, one-shot run, JSONL, slash commands
    coding/ -> engine/ -> models/    agent policy, generic turn loop, model contract
    connections/ -> coding/          adapters for interfaces that coding declares
    ui/                              terminal widgets, independent of the agent

Each test fails with every violation, so the list doubles as the worklist.
"""
from __future__ import annotations

import ast
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
LAYERS = ("engine", "models", "coding", "connections", "modes", "ui", "compat")
ALLOWED = {
    "models": {"models"},
    "engine": {"engine", "models"},
    "ui": {"ui"},
    "coding": {"coding", "engine", "models"},
    "connections": {"connections", "coding", "engine", "models"},
    "modes": {"modes", "coding", "engine", "models", "ui"},
}
ROOT_MODULES = {"__init__", "__main__", "bootstrap", "cli"}
SOURCE_FILES = [
    path
    for path in sorted(ROOT.rglob("*.py"))
    if not {".git", ".zcode", "tests", "__pycache__", "build", "dist"} & set(path.relative_to(ROOT).parts)
]


def module_name(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(["bigcode", *parts])


def package_of(path: Path) -> str:
    parts = list(path.relative_to(ROOT).parts[:-1])
    return ".".join(["bigcode", *parts])


MODULES = {module_name(path): path for path in SOURCE_FILES}
KNOWN = set(MODULES)


def layer(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 2 or (len(parts) == 2 and parts[1] not in ROOT_MODULES) else "root"


def imports(path: Path) -> list[str]:
    """Absolute names imported by a module, with relative imports resolved."""
    package = package_of(path)
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package.split(".")
            # Level 1 is the package that contains the module; each extra level goes up once.
            base = base[: len(base) - (node.level - 1)] if node.level else []
            prefix = ".".join([*base, node.module] if node.module else base)
            if node.level or prefix.startswith("bigcode"):
                found.append(prefix)
                found.extend(f"{prefix}.{alias.name}" for alias in node.names if f"{prefix}.{alias.name}" in KNOWN)
    return found


IO_MODULES = {
    "subprocess", "httpx", "shutil", "fcntl", "msvcrt", "socket", "tempfile", "signal", "urllib.request",
    "importlib.resources", "importlib.util",
}
IO_METHODS = {
    "open", "read_text", "read_bytes", "write_text", "write_bytes", "mkdir", "makedirs", "unlink", "rmdir",
    "rglob", "glob", "iterdir", "rename", "stat", "exists", "is_file", "is_dir", "is_symlink", "touch",
    "mkdtemp", "gettempdir", "which", "rmtree", "urlopen", "create_subprocess_exec", "create_subprocess_shell",
}
# A receiver named like this holds an injected port; anything else is a path, module or client.
PORT_RECEIVER = re.compile(r"(reader|fs|files|store|sandbox|platform)$")


class LayerRules(unittest.TestCase):
    def test_coding_and_engine_reach_the_system_only_through_ports(self) -> None:
        """No file, process or network access of their own: only through an injected interface.

        ``Path.resolve`` is path arithmetic unless it is asked to be strict, which touches the disk.
        """
        violations = []
        for module, path in MODULES.items():
            if not module.startswith(("bigcode.coding.", "bigcode.engine.")):
                continue
            relative = path.relative_to(ROOT).as_posix()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    violations += [f"{relative}:{node.lineno} imports {alias.name}" for alias in node.names if alias.name in IO_MODULES]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    target = node.module
                    if node.module == "importlib":
                        target += "." + node.names[0].name if any(alias.name in {"resources", "util"} for alias in node.names) else ""
                    if target in IO_MODULES:
                        violations.append(f"{relative}:{node.lineno} imports from {target}")
                elif isinstance(node, ast.Call):
                    receiver, name = "", None
                    if isinstance(node.func, ast.Name):
                        name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        name, receiver = node.func.attr, ast.unparse(node.func.value)
                    if name == "resolve":
                        offending = any(
                            keyword.arg == "strict" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
                            for keyword in node.keywords
                        )
                    else:
                        offending = name in IO_METHODS
                    if offending and not PORT_RECEIVER.search(receiver):
                        violations.append(f"{relative}:{node.lineno} calls {receiver + '.' if receiver else ''}{name}")
        self.assertEqual([], violations, "\n" + "\n".join(violations))
    def test_each_layer_only_imports_what_it_is_allowed_to(self) -> None:
        violations = []
        for module, path in MODULES.items():
            owner = layer(module)
            if owner == "compat":
                # The compatibility package forwards to current modules and may use its own siblings.
                continue
            for target in imports(path):
                if not target.startswith("bigcode"):
                    continue
                dependency = layer(target)
                if dependency == "compat":
                    violations.append(f"{path.relative_to(ROOT)} imports compatibility path {target}")
                elif owner in ALLOWED and dependency not in ALLOWED[owner]:
                    violations.append(f"{path.relative_to(ROOT)} ({owner}) imports {target} ({dependency})")
        self.assertEqual([], violations, "\n" + "\n".join(violations))

    def test_third_party_libraries_stay_in_their_adapters(self) -> None:
        homes = {
            "anthropic": {"models.providers"},
            "openai": {"models.providers"},
            "fastmcp": {"connections.mcp"},
            "httpx": {"models", "connections"},
            "rich": {"ui"},
            "prompt_toolkit": {"ui"},
        }
        violations = []
        for module, path in MODULES.items():
            parts = module.split(".")
            for name in imports(path):
                library = name.split(".")[0]
                if library in homes and not any(".".join(parts[1 : 1 + len(home.split("."))]) == home for home in homes[library]):
                    violations.append(f"{path.relative_to(ROOT)} imports {name}")
        self.assertEqual([], violations, "\n" + "\n".join(violations))

    def test_internal_modules_are_reachable_only_through_the_package(self) -> None:
        # A bare `import engine` would load a second copy when the checkout is on sys.path.
        bare = []
        for path in SOURCE_FILES:
            relative = path.relative_to(ROOT).parts
            if relative[:2] == ("compat", "__init__.py") or relative[0] == "__init__.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else (
                    [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
                )
                for name in names:
                    if name.split(".")[0] in LAYERS:
                        bare.append(f"{path.relative_to(ROOT)}: {name}")
        self.assertEqual([], bare, "\n" + "\n".join(bare))

    def test_core_layers_load_without_front_ends_or_adapters(self) -> None:
        # Transitive imports count too, so this is checked in a fresh interpreter.
        script = (
            "import sys, importlib\n"
            "for name in sys.argv[1:]:\n"
            "    importlib.import_module(name)\n"
            "loaded = sorted(m for m in sys.modules if m.split('.')[0] in (\n"
            "    'bigcode', 'anthropic', 'openai', 'httpx', 'fastmcp', 'rich', 'prompt_toolkit'))\n"
            "print('\\n'.join(loaded))\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", script, "bigcode.engine", "bigcode.models", "bigcode.coding"],
            capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        outside = [
            name for name in result.stdout.split("\n") if name
            if name.split(".")[0] != "bigcode" or name.split(".")[1:2] and name.split(".")[1] not in {"engine", "models", "coding"}
        ]
        self.assertEqual([], outside, "importing the core loaded:\n" + "\n".join(outside))


if __name__ == "__main__":
    unittest.main()
