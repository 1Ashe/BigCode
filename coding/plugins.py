from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


PluginLoadStatus = Literal["enabled", "disabled", "failed", "overridden"]


@dataclass(frozen=True)
class PluginSkillEntry:
    plugin_name: str
    name: str | None
    description: str | None
    path: Path


@dataclass(frozen=True)
class PluginAgentEntry:
    plugin_name: str
    name: str | None
    path: Path


@dataclass(frozen=True)
class LoadedPlugin:
    name: str
    description: str
    version: str
    root: Path
    manifest_path: Path
    source: str
    skills: list[PluginSkillEntry] = field(default_factory=list)
    agents: list[PluginAgentEntry] = field(default_factory=list)
    hooks: list[dict[str, Any]] = field(default_factory=list)
    mcp_servers: dict[str, dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PluginLoadReport:
    name: str
    status: PluginLoadStatus
    source: str
    path: str
    reason: str = ""
    skills: int = 0
    agents: int = 0
    hooks: int = 0
    mcp_servers: int = 0


@dataclass
class PluginRegistry:
    plugins: list[LoadedPlugin] = field(default_factory=list)
    reports: list[PluginLoadReport] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def enabled_count(self) -> int:
        return sum(1 for report in self.reports if report.status == "enabled")

    def disabled_count(self) -> int:
        return sum(1 for report in self.reports if report.status == "disabled")

    def failed_count(self) -> int:
        return sum(1 for report in self.reports if report.status == "failed")
