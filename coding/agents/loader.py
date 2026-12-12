from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from bigcode.coding.agents.parser import AgentDef, AgentParseError, parse_agent_file
from bigcode.coding.ports import FileReader

log = logging.getLogger(__name__)

PROJECT_AGENTS_DIR = ".bigcode/agents"
USER_AGENTS_DIR = "~/.bigcode/agents"

if TYPE_CHECKING:
    from bigcode.coding.plugins import PluginAgentEntry


class AgentLoader:
    def __init__(
        self,
        work_dir: str,
        enable_verification: bool = False,
        agent_roots: list[Path] | None = None,
        plugin_agents: list["PluginAgentEntry"] | None = None,
        *,
        reader: FileReader,
    ) -> None:
        self._reader = reader
        self._work_dir = work_dir
        self._enable_verification = enable_verification
        self._agent_roots = agent_roots
        self._plugin_agents = plugin_agents or []
        self._agents: dict[str, AgentDef] = {}

    def _scan_directory(self, path: Path, source: str, reader: FileReader) -> list[AgentDef]:
        results: list[AgentDef] = []
        if not reader.is_dir(path):
            return results

        for entry in sorted(reader.list_dir(path)):
            if not reader.is_file(entry) or entry.suffix != ".md":
                continue
            try:
                agent_def = parse_agent_file(entry, reader)
                agent_def.source = source
                agent_def.file_path = entry
                results.append(agent_def)
            except AgentParseError as e:
                log.warning("Skipping agent file %s: %s", entry, e)
        return results

    def _load_builtins(self) -> list[AgentDef]:
        results: list[AgentDef] = []
        try:
            builtins = self._reader.builtin_agents()
        except (ModuleNotFoundError, TypeError):
            log.warning("Could not load built-in agents package")
            return results

        for item_name, item_path in builtins:
            try:
                raw = self._reader.read_text(item_path)
                from bigcode.coding.agents.parser import parse_frontmatter, _validate_agent_meta

                meta, body = parse_frontmatter(raw)
                _validate_agent_meta(meta, item_name)

                agent_def = AgentDef(
                    agent_type=meta["name"],
                    when_to_use=meta["description"],
                    system_prompt=body,
                    tools=meta.get("tools", []),
                    disallowed_tools=meta.get("disallowedTools", []),
                    model=str(meta.get("model", "inherit")),
                    max_turns=meta.get("maxTurns", 50),
                    permission_mode=str(meta.get("permissionMode", "default")),
                    background=bool(meta.get("background", False)),
                    file_path=None,
                    source="builtin",
                )

                if (
                    agent_def.agent_type == "Verification"
                    and not self._enable_verification
                ):
                    continue

                results.append(agent_def)
            except (AgentParseError, Exception) as e:
                log.warning("Skipping built-in agent %s: %s", item_name, e)

        return results

    def _load_plugin_agents(self) -> list[AgentDef]:
        results: list[AgentDef] = []
        for entry in self._plugin_agents:
            try:
                agent_def = parse_agent_file(entry.path, self._reader)
                agent_def.source = f"plugin:{entry.plugin_name}"
                agent_def.file_path = entry.path
                results.append(agent_def)
            except AgentParseError as e:
                log.warning("Skipping plugin agent file %s: %s", entry.path, e)
        return results

    def load_all(self) -> dict[str, AgentDef]:
        seen: dict[str, AgentDef] = {}

        for agent_def in self._load_builtins():
            seen[agent_def.agent_type] = agent_def

        roots = self._agent_roots
        if roots is None:
            roots = [
                Path(USER_AGENTS_DIR).expanduser(),
                Path(self._work_dir) / PROJECT_AGENTS_DIR,
            ]

        for root in roots:
            for agent_def in self._scan_directory(root, reader=self._reader, source="user" if root == Path(USER_AGENTS_DIR).expanduser() else "project"):
                seen[agent_def.agent_type] = agent_def

        for agent_def in self._load_plugin_agents():
            if agent_def.agent_type not in seen:
                seen[agent_def.agent_type] = agent_def

        self._agents = seen
        return seen

    def get(self, agent_type: str) -> AgentDef | None:
        cached = self._agents.get(agent_type)
        if cached is None:
            return None

        if cached.file_path is not None and self._reader.exists(cached.file_path):
            try:
                reloaded = parse_agent_file(cached.file_path, self._reader)
                reloaded.source = cached.source
                self._agents[agent_type] = reloaded
                return reloaded
            except AgentParseError as e:
                log.warning(
                    "Hot reload failed for %s, using cached: %s",
                    agent_type,
                    e,
                )
        return cached

    def list_agents(self) -> list[tuple[str, str]]:
        return [
            (ad.agent_type, ad.when_to_use) for ad in self._agents.values()
        ]

    def register_plugin_source(self, path: Path) -> None:
        pass
