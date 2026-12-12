from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from bigcode.coding.ports import FileReader

from .models import SkillDefinition, SkillLoadReport
from .parser import SkillParseError, parse_skill_file

if TYPE_CHECKING:
    from bigcode.coding.plugins import PluginSkillEntry


class SkillRegistry:

    def __init__(self) -> None:
        self._skills: dict[str, SkillDefinition] = {}
        self.errors: list[str] = []
        self.reports: list[SkillLoadReport] = []

    def add(self, skill: SkillDefinition) -> None:
        self._skills[skill.name] = skill
        self.reports.append(
            SkillLoadReport(
                name=skill.name,
                status="enabled",
                source=skill.source,
                path=str(skill.skill_md),
                plugin_name=skill.plugin_name,
            )
        )

    def add_report(self, report: SkillLoadReport) -> None:
        self.reports.append(report)
        if report.status == "failed":
            self.errors.append(report.reason or f"failed to load skill {report.name!r}")

    def get(self, name: str) -> SkillDefinition | None:
        return self._skills.get(name)

    def list(self) -> list[SkillDefinition]:
        return list(self._skills.values())

    def capabilities(self) -> list[str]:
        return [f"Skill {skill.name}: {skill.description}" for skill in self.list()]

    def status_counts(self) -> dict[str, int]:
        counts = {"enabled": 0, "disabled": 0, "failed": 0}
        for report in self.reports:
            counts[report.status] += 1
        return counts


def load_skills(
    roots: list[Path],
    *,
    include_builtin: bool = True,
    plugin_skills: list["PluginSkillEntry"] | None = None,
    reader: FileReader,
) -> SkillRegistry:
    registry = SkillRegistry()
    _load_plugin_skill_entries(plugin_skills or [], registry, reader)
    for root in roots:
        if not reader.exists(root) or not reader.is_dir(root):
            continue
        _load_plugin_manifests(root, registry, reader)
        _load_skill_directories(root, registry, reader)
    if include_builtin:
        _load_builtin_skills(registry, reader)
    return registry


def _load_builtin_skills(registry: SkillRegistry, reader: FileReader) -> None:
    try:
        builtin_skills = reader.builtin_skills()
    except (ModuleNotFoundError, TypeError):
        registry.add_report(
            _failed_report("builtin", "builtin", Path("bigcode.connections.resources.skills"), "built-in skills package is unavailable")
        )
        return

    for name, skill_dir in builtin_skills:
        skill_md = skill_dir / "SKILL.md"
        try:
            skill = parse_skill_file(skill_md, source="builtin", reader=reader)
        except SkillParseError as exc:
            registry.add_report(_failed_report(name, "builtin", skill_md, str(exc)))
            continue
        except Exception as exc:
            registry.add_report(_failed_report(name, "builtin", skill_md, f"{skill_md}: {exc}"))
            continue
        if registry.get(skill.name) is None:
            registry.add(skill)


def _load_plugin_skill_entries(entries: list["PluginSkillEntry"], registry: SkillRegistry, reader: FileReader) -> None:
    for entry in entries:
        _load_skill_file(
            entry.path,
            registry,
            name_override=entry.name,
            description_override=entry.description or entry.name or entry.plugin_name,
            source="plugin",
            plugin_name=entry.plugin_name,
            reader=reader,
        )


def _load_plugin_manifests(root: Path, registry: SkillRegistry, reader: FileReader) -> None:
    for manifest_path in sorted(reader.glob(root, "*/.codex-plugin/plugin.json")):
        plugin_root = manifest_path.parent.parent
        manifest, error = reader.read_json(manifest_path)
        if error or not manifest:
            registry.add_report(_failed_report(str(plugin_root.name), "plugin", manifest_path, error or "plugin manifest is empty"))
            continue
        plugin_name = _string_value(manifest.get("name")) or plugin_root.name
        if not _is_enabled(manifest):
            registry.add_report(
                SkillLoadReport(
                    name=plugin_name,
                    status="disabled",
                    source="plugin",
                    path=str(manifest_path),
                    reason="plugin disabled by manifest",
                    plugin_name=plugin_name,
                )
            )
            continue
        skills = manifest.get("skills") or []
        if not isinstance(skills, list):
            registry.add_report(_failed_report(plugin_name, "plugin", manifest_path, "plugin skills must be a list", plugin_name=plugin_name))
            continue
        for index, entry in enumerate(skills):
            if not isinstance(entry, dict):
                registry.add_report(_failed_report(f"{plugin_name}:skill-{index}", "plugin", manifest_path, "skill entry must be an object", plugin_name=plugin_name))
                continue
            if not _is_enabled(entry):
                disabled_name = _string_value(entry.get("name")) or f"{plugin_name}:skill-{index}"
                registry.add_report(
                    SkillLoadReport(
                        name=disabled_name,
                        status="disabled",
                        source="plugin",
                        path=str(manifest_path),
                        reason="skill disabled by manifest",
                        plugin_name=plugin_name,
                    )
                )
                continue
            rel_path = _string_value(entry.get("path")) or "SKILL.md"
            try:
                skill_md = _resolve_manifest_path(plugin_root, rel_path, reader)
            except Exception as exc:
                registry.add_report(_failed_report(_string_value(entry.get("name")) or plugin_name, "plugin", manifest_path, str(exc), plugin_name=plugin_name))
                continue
            _load_skill_file(
                skill_md,
                registry,
                name_override=_string_value(entry.get("name")),
                reader=reader,
                description_override=(
                    _string_value(entry.get("description"))
                    or _string_value(manifest.get("description"))
                    or _string_value(entry.get("name"))
                    or plugin_name
                ),
                source="plugin",
                plugin_name=plugin_name,
            )


def _load_skill_directories(root: Path, registry: SkillRegistry, reader: FileReader) -> None:
    for skill_md in sorted(reader.glob(root, "*/SKILL.md")):
        if reader.exists(skill_md.parent / ".codex-plugin" / "plugin.json"):
            continue
        _load_skill_file(skill_md, registry, source="skill", reader=reader)


def _load_skill_file(
    skill_md: Path,
    registry: SkillRegistry,
    *,
    name_override: str | None = None,
    description_override: str | None = None,
    source: str,
    plugin_name: str | None = None,
    reader: FileReader,
) -> None:
    try:
        registry.add(
            parse_skill_file(
                skill_md,
                source=source,
                plugin_name=plugin_name,
                name_override=name_override,
                description_override=description_override,
                reader=reader,
            )
        )
    except SkillParseError as exc:
        registry.add_report(_failed_report(name_override or skill_md.parent.name, source, skill_md, str(exc), plugin_name=plugin_name))
    except Exception as exc:
        registry.add_report(_failed_report(name_override or skill_md.parent.name, source, skill_md, f"{skill_md}: {exc}", plugin_name=plugin_name))


def _resolve_manifest_path(plugin_root: Path, rel_path: str, reader: FileReader) -> Path:
    requested = Path(rel_path)
    if requested.is_absolute() or ".." in requested.parts:
        raise RuntimeError("skill path must be relative and stay inside plugin root")
    candidate = reader.resolve(plugin_root / requested, strict=True)
    candidate.relative_to(reader.resolve(plugin_root, strict=True))
    if reader.is_dir(candidate):
        candidate = reader.resolve(candidate / "SKILL.md", strict=True)
        candidate.relative_to(reader.resolve(plugin_root, strict=True))
    if not reader.is_file(candidate) or candidate.name != "SKILL.md":
        raise RuntimeError("skill path must point to a SKILL.md file")
    return candidate


def _is_enabled(data: dict[str, Any]) -> bool:
    return bool(data.get("enabled", True))


def _string_value(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _failed_report(name: str, source: str, path: Path, reason: str, *, plugin_name: str | None = None) -> SkillLoadReport:
    return SkillLoadReport(name=name, status="failed", source=source, path=str(path), reason=reason, plugin_name=plugin_name)
