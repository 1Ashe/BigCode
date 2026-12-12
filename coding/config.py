from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bigcode.models.types import ModelCapabilities, ModelProtocol, ResolvedModel

if TYPE_CHECKING:
    from bigcode.coding.hooks import Hook
    from bigcode.coding.plugins import PluginAgentEntry, PluginLoadReport, PluginSkillEntry
    from bigcode.coding.sandbox.models import SandboxConfig


@dataclass(frozen=True)
class McpServerConfig:
    name: str
    config: dict[str, Any]
    enabled: bool = True

    @property
    def description(self) -> str:
        return str(self.config.get("description", "")).strip()


@dataclass(frozen=True)
class CompactConfig:

    snip_trigger_ratio: float = 0.65
    snip_target_ratio: float = 0.55
    micro_trigger_ratio: float = 0.75
    collapse_trigger_ratio: float = 0.85
    collapse_target_ratio: float = 0.70
    fast_trigger_ratio: float = 0.93

    summary_max_tokens: int = 20000
    summary_min_tokens: int = 4000
    summary_output_ratio: float = 0.10

    safety_margin_min_tokens: int = 4000
    safety_margin_max_tokens: int = 20000
    safety_margin_ratio: float = 0.06

    working_reserve_tokens: int = 5000

    time_microcompact_enabled: bool = True
    time_microcompact_gap_minutes: int = 60
    time_microcompact_keep_recent: int = 5
    snip_enabled: bool = True
    snip_min_messages: int = 6
    snip_min_tokens: int = 2000
    context_collapse_enabled: bool = False
    collapse_min_tokens_saved: int = 2000
    collapse_max_spans_per_pass: int = 2
    auto_compact_enabled: bool = True
    auto_keep_tokens: int = 40000
    auto_min_keep_messages: int = 6
    auto_max_failures: int = 3
    protected_tail_messages: int = 8
    protected_tail_tokens: int = 8000
    auto_keep_files: int = 5
    auto_keep_conversations: int = 3


@dataclass(frozen=True)
class RuntimeConfig:
    cwd: Path
    repo_root: Path
    bigcode_home: Path
    project_state_dir: Path
    config_roots: list[Path]
    default_model_ref: str | None
    models: dict[str, ResolvedModel]
    workspace_roots: list[Path]
    permission_context: "ToolPermissionContext"
    mcp_servers: dict[str, McpServerConfig]
    mcp_enabled: bool
    skill_roots: list[Path]
    agent_roots: list[Path]
    instruction_paths: list[Path]
    plan_default_dir: Path
    plugin_roots: list[Path] = field(default_factory=list)
    plugin_reports: list["PluginLoadReport"] = field(default_factory=list)
    plugin_skills: list["PluginSkillEntry"] = field(default_factory=list)
    plugin_agents: list["PluginAgentEntry"] = field(default_factory=list)
    enable_verification_agent: bool = False
    compact: CompactConfig = field(default_factory=CompactConfig)
    sandbox_config: "SandboxConfig | None" = None
    worktree_symlink_directories: list[str] = field(default_factory=list)
    task_default_list_id: str | None = None
    hooks: list["Hook"] = field(default_factory=list)
    config_errors: list[str] = field(default_factory=list)
    team_repo_root_override: Path | None = None
    team_project_state_dir_override: Path | None = None
