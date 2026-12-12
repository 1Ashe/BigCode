from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from bigcode.connections.storage.jsonio import read_json_file

from bigcode.coding.plugins import LoadedPlugin, PluginAgentEntry, PluginLoadReport, PluginRegistry, PluginSkillEntry


_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MANIFESTS = (
    ".bigcode-plugin/plugin.json",
    ".codex-plugin/plugin.json",
)


def load_plugins(roots: list[Path]) -> PluginRegistry:
    registry = PluginRegistry()
    selected: dict[str, LoadedPlugin] = {}
    selected_source: dict[str, str] = {}

    for root in roots:
        if not root.exists() or not root.is_dir():
            continue
        for plugin_root in sorted((item for item in root.iterdir() if item.is_dir()), key=lambda item: item.name):
            loaded = _load_one(plugin_root, source=str(root))
            registry.reports.extend(loaded.reports)
            registry.errors.extend(loaded.errors)
            if loaded.plugin is None:
                continue
            previous = selected.get(loaded.plugin.name)
            if previous is not None:
                registry.reports.append(
                    PluginLoadReport(
                        name=previous.name,
                        status="overridden",
                        source=selected_source.get(previous.name, ""),
                        path=str(previous.manifest_path),
                        reason=f"overridden by {loaded.plugin.manifest_path}",
                    )
                )
            selected[loaded.plugin.name] = loaded.plugin
            selected_source[loaded.plugin.name] = str(root)

    registry.plugins = list(selected.values())
    return registry


class _OneResult:
    def __init__(
        self,
        *,
        plugin: LoadedPlugin | None = None,
        reports: list[PluginLoadReport] | None = None,
        errors: list[str] | None = None,
    ) -> None:
        self.plugin = plugin
        self.reports = reports or []
        self.errors = errors or []


def _load_one(plugin_root: Path, *, source: str) -> _OneResult:
    manifest_path = _find_manifest(plugin_root)
    if manifest_path is None:
        return _OneResult()

    manifest, error = read_json_file(manifest_path)
    if error or not manifest:
        name = plugin_root.name
        reason = error or "plugin manifest is empty"
        return _failed(name, source, manifest_path, reason)
    if not isinstance(manifest, dict):
        return _failed(plugin_root.name, source, manifest_path, "plugin manifest must be an object")

    name = _string_value(manifest.get("name")) or plugin_root.name
    if not _NAME_RE.match(name):
        return _failed(name, source, manifest_path, f"invalid plugin name {name!r}")

    if not bool(manifest.get("enabled", True)):
        return _OneResult(
            reports=[
                PluginLoadReport(
                    name=name,
                    status="disabled",
                    source=source,
                    path=str(manifest_path),
                    reason="plugin disabled by manifest",
                )
            ]
        )

    errors: list[str] = []
    skills = _load_skill_entries(name, plugin_root, manifest_path, manifest.get("skills"), errors)
    agents = _load_agent_entries(name, plugin_root, manifest_path, manifest.get("agents"), errors)
    hooks = _load_hook_entries(name, manifest.get("hooks"), manifest_path, errors)
    mcp_servers = _load_mcp_servers(name, manifest.get("mcpServers"), manifest_path, errors)

    plugin = LoadedPlugin(
        name=name,
        description=_string_value(manifest.get("description")) or "",
        version=_string_value(manifest.get("version")) or "",
        root=plugin_root.resolve(strict=False),
        manifest_path=manifest_path.resolve(strict=False),
        source=source,
        skills=skills,
        agents=agents,
        hooks=hooks,
        mcp_servers=mcp_servers,
        errors=errors,
    )
    report = PluginLoadReport(
        name=name,
        status="enabled",
        source=source,
        path=str(manifest_path),
        reason="; ".join(errors),
        skills=len(skills),
        agents=len(agents),
        hooks=len(hooks),
        mcp_servers=len(mcp_servers),
    )
    return _OneResult(plugin=plugin, reports=[report], errors=errors)


def _find_manifest(plugin_root: Path) -> Path | None:
    for rel_path in _MANIFESTS:
        candidate = plugin_root / rel_path
        if candidate.is_file():
            return candidate
    return None


def _load_skill_entries(
    plugin_name: str,
    plugin_root: Path,
    manifest_path: Path,
    raw: Any,
    errors: list[str],
) -> list[PluginSkillEntry]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append(f"{manifest_path}: skills must be a list")
        return []
    entries: list[PluginSkillEntry] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"{manifest_path}: skills[{index}] must be an object")
            continue
        if not bool(item.get("enabled", True)):
            continue
        try:
            path = _resolve_plugin_file(plugin_root, _string_value(item.get("path")) or "SKILL.md")
        except RuntimeError as exc:
            errors.append(f"{manifest_path}: skills[{index}] {exc}")
            continue
        if path.name != "SKILL.md":
            errors.append(f"{manifest_path}: skills[{index}] path must point to a SKILL.md file")
            continue
        entries.append(
            PluginSkillEntry(
                plugin_name=plugin_name,
                name=_string_value(item.get("name")),
                description=_string_value(item.get("description")),
                path=path,
            )
        )
    return entries


def _load_agent_entries(
    plugin_name: str,
    plugin_root: Path,
    manifest_path: Path,
    raw: Any,
    errors: list[str],
) -> list[PluginAgentEntry]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append(f"{manifest_path}: agents must be a list")
        return []
    entries: list[PluginAgentEntry] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"{manifest_path}: agents[{index}] must be an object")
            continue
        if not bool(item.get("enabled", True)):
            continue
        rel_path = _string_value(item.get("path"))
        if rel_path is None:
            errors.append(f"{manifest_path}: agents[{index}] requires path")
            continue
        try:
            path = _resolve_plugin_file(plugin_root, rel_path)
        except RuntimeError as exc:
            errors.append(f"{manifest_path}: agents[{index}] {exc}")
            continue
        if path.suffix != ".md":
            errors.append(f"{manifest_path}: agents[{index}] path must point to a markdown file")
            continue
        entries.append(PluginAgentEntry(plugin_name=plugin_name, name=_string_value(item.get("name")), path=path))
    return entries


def _load_hook_entries(plugin_name: str, raw: Any, manifest_path: Path, errors: list[str]) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append(f"{manifest_path}: hooks must be a list")
        return []
    hooks: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            errors.append(f"{manifest_path}: hooks[{index}] must be an object")
            continue
        if not bool(item.get("enabled", True)):
            continue
        hook = copy.deepcopy(item)
        hook_id = _string_value(hook.get("id")) or f"hook-{index}"
        hook["id"] = hook_id if hook_id.startswith(f"{plugin_name}:") else f"{plugin_name}:{hook_id}"
        hooks.append(hook)
    return hooks


def _load_mcp_servers(plugin_name: str, raw: Any, manifest_path: Path, errors: list[str]) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        errors.append(f"{manifest_path}: mcpServers must be an object")
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, cfg in raw.items():
        server_name = str(name)
        if not _NAME_RE.match(server_name):
            errors.append(f"{manifest_path}: invalid MCP server name {server_name!r}")
            continue
        if not isinstance(cfg, dict):
            errors.append(f"{manifest_path}: MCP server {server_name!r} must be an object")
            continue
        out[f"{plugin_name}.{server_name}"] = copy.deepcopy(cfg)
    return out


def _resolve_plugin_file(plugin_root: Path, rel_path: str) -> Path:
    requested = Path(rel_path)
    if requested.is_absolute() or ".." in requested.parts:
        raise RuntimeError("path must be relative and stay inside plugin root")
    root = plugin_root.resolve(strict=True)
    candidate = (root / requested).resolve(strict=True)
    candidate.relative_to(root)
    if not candidate.is_file():
        raise RuntimeError("path must point to an existing file")
    return candidate


def _string_value(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _failed(name: str, source: str, path: Path, reason: str) -> _OneResult:
    return _OneResult(
        reports=[PluginLoadReport(name=name, status="failed", source=source, path=str(path), reason=reason)],
        errors=[f"{path}: {reason}"],
    )
