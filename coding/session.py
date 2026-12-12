from __future__ import annotations

import asyncio
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, AsyncIterator

from bigcode.engine.events import AgentEvent
from bigcode.coding.config import ResolvedModel, RuntimeConfig
from bigcode.coding.context.budget import ToolBudgetState
from bigcode.coding.context.builder import ContextBuildDeps
from bigcode.coding.context.compact import ContextCompactState
from bigcode.coding.context.messages import (
    AssistantMessage,
    AttachmentMessage,
    CompactRecordMessage,
    MessageBase,
    SystemPromptMessage,
    UserMessage,
    text_from_blocks,
)
from bigcode.coding.context.system_prompt import build_environment_context, build_system_prompt
from bigcode.coding.context.transcript import SessionState
from bigcode.coding.hooks import HookContext, HookEngine, LifecycleEvent
from bigcode.coding.memory import MemoryManager, schedule_memory_extraction
from bigcode.coding.plan import PlanModeState
from bigcode.coding.skills import load_skills
from bigcode.coding.skills.directory import register_skill_tools
from bigcode.coding.skills.parser import substitute_arguments
from bigcode.coding.agents import AgentDef, AgentLoader, RunningSubagent, TaskManager, build_teammate_tools
from bigcode.coding.tasks import get_task_list_id, sanitize_task_list_id
from bigcode.coding.tools import ToolExecutionContext, ToolRegistry, ToolRunner, build_default_registry
from bigcode.coding.tools.mcp import register_mcp_tools_from_capabilities
from bigcode.coding.tools.permissions import ToolPermissionContext, PermissionRule
from bigcode.coding.tools.read_file_state import ReadFileState
from bigcode.coding.teams import TeamManager


from bigcode.engine.loop import ModelRequest, run_turn
from .history import SessionHistory
from .turn import CodingTurn
from .services import SessionServices
from .summary import summarize_context
from .agents.supervisor import AgentSupervisor
from .workspace import _config_with_runtime_paths, _dedupe_paths, _team_sandbox_paths, _init_sandbox_config


class AgentSession:
    def __init__(
        self,
        config: RuntimeConfig,
        *,
        services: SessionServices,
        session_id: str | None = None,
        model_ref: str | None = None,
        registry: ToolRegistry | None = None,
        non_interactive: bool = False,
        transcript_path: Path | None = None,
        persist_snapshot: bool = True,
        load_transcript: bool = True,
        abort_event: threading.Event | None = None,
        system_instruction: str | None = None,
        is_main_thread: bool = True,
        initial_messages: list[MessageBase] | None = None,
    ) -> None:
        explicit_model_ref = model_ref is not None
        self.config = config
        self.persist_snapshot = persist_snapshot
        self.is_main_thread = is_main_thread
        registry_provided = registry is not None

        self.services = services
        if persist_snapshot and is_main_thread:
            services.files.cleanup(config.project_state_dir)
        self.supervisor = AgentSupervisor(self)
        self._started = False
        self._shutdown_task: asyncio.Task[None] | None = None
        self._owns_abort_event = abort_event is None
        self.session_id = session_id or services.files.next_session_id(config.project_state_dir)
        self.history = SessionHistory(config.project_state_dir, self.session_id, services.files, transcript_path=transcript_path, persist_snapshot=persist_snapshot)
        snapshot = self.history.load_snapshot() if session_id else None
        env_task_list_id = os.environ.get("BIGCODE_TASK_LIST_ID", "").strip()
        self.task_list_id = (snapshot.task_list_id if snapshot else None) or env_task_list_id or config.task_default_list_id or self.session_id
        self.model_ref = model_ref or (snapshot.model if snapshot else None) or config.default_model_ref

        self.permission_context = _clone_permission_context(config.permission_context)
        if snapshot and snapshot.permission_mode in {"default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto"}:
            self.permission_context.mode = snapshot.permission_mode

        self.base_workspace_roots = _dedupe_paths([*config.workspace_roots])
        self.effective_cwd = config.cwd
        self.effective_workspace_roots = list(self.base_workspace_roots)
        self.runtime_config = _config_with_runtime_paths(config, self.effective_cwd, self.effective_workspace_roots)
        self.worktree_manager = services.worktree
        restored_worktree = self.worktree_manager.restore_session() if is_main_thread else None
        if restored_worktree is not None:
            self.set_effective_cwd(Path(restored_worktree.worktree_path), include_workspace_root=True, save_snapshot=False)

        self.sandbox_config = None

        self.registry = registry or build_default_registry()
        self.runner = ToolRunner(self.registry)
        self.messages = self.history.messages
        self.compact_state = ContextCompactState(
            turn_index=snapshot.compact_turn_index if snapshot else 0,
            auto_compact_failures=snapshot.compact_auto_failures if snapshot else 0,
        )
        self.tool_budget_state = ToolBudgetState(
            seen_ids=set(snapshot.tool_budget_seen_ids) if snapshot else set(),
            replacements=dict(snapshot.tool_budget_replacements) if snapshot else {},
        )

        self.read_file_state = ReadFileState.from_snapshot(snapshot.read_file_snapshots) if snapshot else ReadFileState()
        self.loaded_skills: set[str] = set(snapshot.loaded_skills if snapshot else [])
        self.active_skills: dict[str, str] = dict(snapshot.active_skills if snapshot else {})
        self.last_verification: dict[str, Any] | None = snapshot.last_verification if snapshot else None
        self.abort_event = abort_event or threading.Event()
        self.plan_state = PlanModeState()
        self.plan_store = services.plan_store(config.plan_default_dir)
        if snapshot and snapshot.plan_state:
            self.plan_state.apply_snapshot(snapshot.plan_state)
        self._repair_plan_state_after_restore()
        self.task_manager = TaskManager()
        self.team_manager = TeamManager(
            project_state_dir=config.project_state_dir,
            worktree_manager=self.worktree_manager,
            trace_manager=None,
            task_store=services.task_store,
            files=services.team_files,
            detect_backend=services.detect_backend,
        )
        self.agent_loader = AgentLoader(
            str(config.cwd),
            enable_verification=config.enable_verification_agent,
            agent_roots=config.agent_roots,
            plugin_agents=config.plugin_agents,
            reader=services.reader,
        )
        self.agent_loader.load_all()
        self.skill_registry = load_skills(config.skill_roots, plugin_skills=config.plugin_skills, reader=services.reader)
        self.mcp_manager = services.mcp
        self.non_interactive = non_interactive
        self.approval_callback = services.approval
        self.plan_approval_callback = services.plan_approval
        self.question_callback = services.question
        self.terminal_interaction_callback: Any | None = None
        self.approval_cache: dict[str, bool] = {}
        self.hook_engine = HookEngine([replace(hook) for hook in config.hooks], runner=services.process, http=services.http)
        self._capability_index_sessions: set[str] = set()
        self.memory_manager = MemoryManager(services.memory_store(config)) if is_main_thread else None
        self._memory_tasks: set[asyncio.Task[None]] = set()
        self._mcp_discovery_task: asyncio.Task[list[str]] | None = None

        self.transcript = self.history.transcript
        self.artifact_store = services.artifact_store(config.project_state_dir, self.session_id)
        self.team_name = snapshot.team_name if snapshot else None
        self.teammate_name = snapshot.teammate_name if snapshot else None
        self.team_role = snapshot.team_role if snapshot else None
        if session_id and load_transcript:
            replayed = self.history.replay()
            self._apply_replayed_state(replayed.state, preserve_model_override=explicit_model_ref)
        self.coordinator_mode = False
        self.team_max_turns = 50
        teammate_agent_type = os.environ.get("BIGCODE_TEAM_AGENT_TYPE", "").strip() or None
        teammate_permission_mode = os.environ.get("BIGCODE_TEAM_PERMISSION_MODE", "").strip() or None
        teammate_max_turns = os.environ.get("BIGCODE_TEAM_MAX_TURNS", "").strip() or None
        if not self.team_name:
            env_team_name = os.environ.get("BIGCODE_TEAM_NAME", "").strip()
            env_teammate_name = os.environ.get("BIGCODE_TEAMMATE_NAME", "").strip()
            if env_team_name:
                self.team_name = env_team_name
                self.teammate_name = env_teammate_name or None
                self.team_role = os.environ.get("BIGCODE_TEAM_ROLE", "").strip() or "teammate"
                if not env_task_list_id and not (snapshot and snapshot.task_list_id):
                    self.task_list_id = sanitize_task_list_id(env_team_name)
        if teammate_permission_mode in {"default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto"}:
            self.permission_context.mode = teammate_permission_mode
        self.runtime_config = replace(self.runtime_config, permission_context=self.permission_context)
        if teammate_max_turns and teammate_max_turns.isdigit():
            self.team_max_turns = max(1, int(teammate_max_turns))
        if self.team_name and self.team_role == "teammate" and not registry_provided:
            self._configure_teammate_registry(teammate_agent_type)
        if session_id and load_transcript:
            self._inject_resume_gap_reminder()
            self._inject_resume_memory_context()
        if initial_messages is not None:
            self.system_prompt = build_system_prompt(
                cwd=self.runtime_config.cwd,
                repo_root=self.config.repo_root,
                tool_names=[tool.name for tool in self.registry.list_tools()],
                instruction_paths=self.config.instruction_paths,
                role_instruction=system_instruction,
                permission_mode=self.permission_context.mode,
                memory_content=self.memory_manager.load_index_for_prompt() if self.memory_manager else "",
                reader=services.reader,
            ).render()
            self.append_messages(initial_messages, save_snapshot=False)
        else:
            system_prompt_message = next(
                (message for message in self.messages if isinstance(message, SystemPromptMessage)),
                None,
            )
            if system_prompt_message:
                self.system_prompt = system_prompt_message.prompt
                self._inject_runtime_environment_update_if_needed(system_prompt_message)
            elif snapshot and snapshot.system_prompt:
                self.system_prompt = snapshot.system_prompt
                system_prompt_message = SystemPromptMessage(self.system_prompt)
                self.append_message(system_prompt_message, save_snapshot=False)
            else:
                self.system_prompt = build_system_prompt(
                    cwd=self.runtime_config.cwd,
                    repo_root=self.config.repo_root,
                    tool_names=[tool.name for tool in self.registry.list_tools()],
                    instruction_paths=self.config.instruction_paths,
                    role_instruction=system_instruction,
                    permission_mode=self.permission_context.mode,
                    memory_content=self.memory_manager.load_index_for_prompt() if self.memory_manager else "",
                    reader=services.reader,
                ).render()
                system_prompt_message = SystemPromptMessage(self.system_prompt)
                self.append_message(system_prompt_message, save_snapshot=False)
                environment = UserMessage(
                    build_environment_context(
                        config=self.runtime_config,
                        registry=self.registry,
                        model_ref=self.model_ref,
                        capabilities=self._capabilities(),
                        reader=services.reader,
                    ),
                    is_meta=True,
                    origin="environment",
                )
                self.append_message(environment, save_snapshot=False)
        self._active_skill_message_uuid: str | None = None
        self._registered_skill_tools: dict[str, list[str]] = {}
        self._refresh_active_skill_message(save_snapshot=False)
        self._inject_team_workflow_reminder(save_snapshot=False)
        if self.team_name and self.team_role == "teammate":
            team = self.team_manager.get_team(self.team_name)
            if team is not None:
                member = team.get_member(self.session_id) or (team.get_member(self.teammate_name or "") if self.teammate_name else None)
                if member is not None and self.teammate_name is None:
                    self.teammate_name = member.name
                if self.teammate_name:
                    self.team_manager.set_member_active(self.team_name, self.teammate_name, True)
        self._refresh_runtime_and_sandbox()

    def _inject_runtime_environment_update_if_needed(self, system_prompt_message: SystemPromptMessage) -> None:

        if self.team_role != "teammate":
            return
        expected_mode = f"Permission mode: {self.permission_context.mode}"
        expected_cwd = f"Working directory: {self.runtime_config.cwd}"
        prompt = system_prompt_message.prompt or ""
        if expected_mode in prompt and expected_cwd in prompt:
            return
        for message in self.messages:
            if not isinstance(message, UserMessage) or message.origin != "runtime-environment":
                continue
            text = text_from_blocks(message.content)
            if expected_mode in text and expected_cwd in text:
                return
        update = UserMessage(
            "Current teammate runtime context. This supersedes any stale environment "
            "details loaded from an older transcript.\n\n"
            + build_environment_context(
                config=self.runtime_config,
                registry=self.registry,
                model_ref=self.model_ref,
                capabilities=self._capabilities(),
                reader=services.reader,
            ),
            is_meta=True,
            origin="runtime-environment",
        )
        self.append_message(update)

    @property
    def model(self) -> ResolvedModel:
        if not self.model_ref:
            raise RuntimeError("No default model configured. Add .bigcode/models.json and default_model.")
        model = self.config.models.get(self.model_ref)
        if not model:
            raise RuntimeError(f"Model {self.model_ref!r} is not configured.")
        return model

    def make_tool_context(self) -> ToolExecutionContext:
        self._refresh_runtime_and_sandbox()
        from .tool_services import build_tool_services

        return ToolExecutionContext(
            cwd=self.runtime_config.cwd,
            workspace_roots=_dedupe_paths([*self.effective_workspace_roots, self.config.project_state_dir]),
            permission_context=self.permission_context,
            read_file_state=self.read_file_state,
            abort_event=self.abort_event,
            session_id=self.session_id,
            is_non_interactive_session=self.non_interactive,
            plan_state=self.plan_state,
            plan_store=self.plan_store,
            skill_registry=self.skill_registry,
            mcp_manager=self.mcp_manager,
            services=build_tool_services(self, capabilities=self._capabilities, team_changed=self._inject_team_workflow_reminder),
            question_callback=self.question_callback,
            artifact_store=self.artifact_store,
            project_state_dir=self.config.project_state_dir,
            tool_registry=self.registry,
            approval_callback=self.approval_callback,
            plan_approval_callback=self.plan_approval_callback,
            terminal_interaction_callback=self.terminal_interaction_callback,
            approval_cache=self.approval_cache,
            sandbox_config=self.sandbox_config,
            hook_engine=self.hook_engine,
            fs=self.services.fs,
            process=self.services.process,
            http=self.services.http,
        )

    def _configure_teammate_registry(self, teammate_agent_type: str | None) -> None:
        if not self.team_name or self.team_role != "teammate":
            return
        team = self.team_manager.get_team(self.team_name)
        member = None
        backend_type = "in-process"
        if team is not None:
            member = team.get_member(self.session_id) or (team.get_member(self.teammate_name or "") if self.teammate_name else None)
            if member is not None:
                backend_type = member.backend_type or backend_type
        definition = _runtime_teammate_definition(self, teammate_agent_type)
        self.registry = build_teammate_tools(
            build_default_registry(),
            self.team_manager,
            self.team_name,
            self.session_id,
            self.teammate_name or "",
            backend_type=backend_type,
            definition=definition,
        )
        self.runner.registry = self.registry

    def _refresh_runtime_and_sandbox(self) -> None:
        self.runtime_config = replace(
            _config_with_runtime_paths(self.config, self.effective_cwd, self.effective_workspace_roots),
            permission_context=self.permission_context,
        )
        extra_allow_write, extra_allow_read = _team_sandbox_paths(self)
        self.sandbox_config = _init_sandbox_config(
            config=self.runtime_config,
            permission_context=self.permission_context,
            extra_allow_write=extra_allow_write,
            extra_allow_read=extra_allow_read,
            reader=self.services.reader,
            sandbox=self.services.sandbox,
        )

    def _apply_replayed_state(self, state: SessionState, *, preserve_model_override: bool) -> None:
        seen = state.seen_metadata_types
        if "model_set" in seen and state.model and not preserve_model_override:
            self.model_ref = state.model
        if "task_list_id_set" in seen and state.task_list_id:
            self.task_list_id = state.task_list_id
        if "permission_mode_set" in seen and state.permission_mode in {"default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto"}:
            self.permission_context.mode = state.permission_mode
        if "cwd_set" in seen and state.cwd:
            include_workspace_root = Path(state.cwd).resolve(strict=False) != self.config.cwd.resolve(strict=False)
            self.set_effective_cwd(Path(state.cwd), include_workspace_root=include_workspace_root, save_snapshot=False)
        if "active_skills_set" in seen:
            self.active_skills = dict(state.active_skills)
        if "loaded_skill_added" in seen:
            self.loaded_skills = set(state.loaded_skills)
        if "last_verification_set" in seen:
            self.last_verification = dict(state.last_verification) if state.last_verification else None
        if "tool_budget_state_set" in seen:
            self.tool_budget_state = ToolBudgetState(
                seen_ids=set(state.tool_budget_seen_ids),
                replacements=dict(state.tool_budget_replacements),
            )
        if "read_file_state_snapshot" in seen:
            self.read_file_state = ReadFileState.from_snapshot(state.read_file_snapshots)
        if "plan_state_set" in seen:
            self.plan_state.apply_snapshot(state.plan_state)
        self._repair_plan_state_after_restore()
        if "compact_state_set" in seen:
            self.compact_state = ContextCompactState(
                turn_index=state.compact_turn_index,
                step_index=state.compact_step_index,
                snip_applied_turn=state.compact_snip_applied_turn,
                auto_compact_failures=state.compact_auto_failures,
            )
        if "team_state_set" in seen:
            self.team_name = state.team_name
            self.teammate_name = state.teammate_name
            self.team_role = state.team_role

    def _repair_plan_state_after_restore(self) -> None:
        if self.permission_context.mode == "plan":
            self.plan_state.active = True
            if not self.plan_state.pre_plan_permission_mode or self.plan_state.pre_plan_permission_mode == "plan":
                self.plan_state.pre_plan_permission_mode = "default"
            if not self.plan_state.plan_file:
                path = self.plan_store.get_path(self.session_id)
                self.plan_state.plan_file = str(path)
                self.plan_state.plan_slug = path.stem
            elif not self.plan_state.plan_slug:
                self.plan_state.plan_slug = Path(self.plan_state.plan_file).stem
        elif self.plan_state.active:
            self.plan_state.active = False

    def set_effective_cwd(
        self,
        cwd: Path,
        *,
        include_workspace_root: bool,
        save_snapshot: bool = True,
        announce: bool = False,
    ) -> None:
        previous_cwd = self.effective_cwd
        resolved = cwd.expanduser().resolve(strict=False)
        roots = [resolved] if include_workspace_root else list(self.base_workspace_roots)
        self.effective_cwd = resolved
        self.effective_workspace_roots = _dedupe_paths(roots)
        self._refresh_runtime_and_sandbox()
        if announce:
            note = UserMessage(
                (
                    "<worktree-context>\n"
                    f"Working directory is now: {self.effective_cwd}\n"
                    f"Previous directory was: {previous_cwd}\n"
                    "Use the current worktree path for file reads and edits.\n"
                    "</worktree-context>"
                ),
                is_meta=True,
                origin="worktree-context",
            )
            self.append_message(note, save_snapshot=False)
        if save_snapshot:
            self._save_snapshot()

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        await self._run_hook_event(LifecycleEvent.STARTUP.value)
        await self._run_hook_event(LifecycleEvent.SESSION_START.value)
        self._start_mcp_discovery_background()
        self._save_snapshot()

    def create_child(self, config: RuntimeConfig, **kwargs: Any) -> AgentSession:
        return self.services.child_factory(config, **kwargs)

    async def handle_command(self, line: str) -> bool:
        if self.services.command is None:
            raise RuntimeError("This session has no command handler.")
        return await self.services.command(self, line)

    async def _run_hook_event(self, event: str, *, message: str = "", error: str = "") -> None:
        try:
            await self.hook_engine.run_hooks(
                event,
                HookContext(
                    event_name=event,
                    message=message,
                    error=error,
                ),
            )
        except Exception:
            return

    async def shutdown(self) -> None:
        if self._shutdown_task is None:
            self._shutdown_task = asyncio.create_task(self._shutdown())
        await asyncio.shield(self._shutdown_task)

    async def _shutdown(self) -> None:
        await self._run_hook_event(LifecycleEvent.SESSION_END.value)
        await self._run_hook_event(LifecycleEvent.SHUTDOWN.value)
        if self.team_role == "teammate" and self.teammate_name:
            try:
                self.services.task_store(self.config.project_state_dir).unassign_owner_tasks(
                    get_task_list_id(self),
                    [self.teammate_name],
                    "teammate shutdown",
                )
            except Exception:
                pass
        await self.close_resources()

    async def close_resources(self) -> None:
        tasks = list(self._memory_tasks)
        if self._mcp_discovery_task is not None:
            tasks.append(self._mcp_discovery_task)
            self._mcp_discovery_task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._memory_tasks.clear()
        await self.supervisor.close()
        await self.team_manager.close()
        await self.hook_engine.close()
        if self.services.owns_mcp:
            try:
                await self.mcp_manager.close_all()
            except Exception:
                pass

    async def run_turn_stream(self, prompt: str, *, max_steps: int = 50) -> AsyncIterator[AgentEvent]:
        if self._owns_abort_event:
            self.abort_event.clear()
        async for event in run_turn(CodingTurn(self), prompt, max_steps=max_steps):
            yield event

    def model_request(self, system_prompt: str, messages: list[Any], tools: list[dict[str, Any]]) -> ModelRequest:
        client = self.services.model_factory(self.model)
        return ModelRequest(self.model.ref, system_prompt, messages, tools, client.stream)

    async def run_subagent(
        self,
        definition: AgentDef,
        prompt: str,
        *,
        model_ref: str | None = None,
        agent_id: str | None = None,
        is_background: bool = False,
        sidechain_transcript_path: Path | None = None,
        abort_event: threading.Event | None = None,
        initial_messages: list[MessageBase] | None = None,
    ) -> dict[str, Any]:
        return await self.supervisor.run_subagent(definition, prompt, model_ref=model_ref, agent_id=agent_id, is_background=is_background, sidechain_transcript_path=sidechain_transcript_path, abort_event=abort_event, initial_messages=initial_messages)

    async def start_running_subagent(
        self,
        definition: AgentDef,
        prompt: str,
        *,
        model_ref: str | None = None,
        agent_id: str | None = None,
        is_background: bool = False,
        sidechain_transcript_path: Path | None = None,
        abort_event: threading.Event | None = None,
        initial_messages: list[MessageBase] | None = None,
    ) -> RunningSubagent:
        return await self.supervisor.start_running_subagent(definition, prompt, model_ref=model_ref, agent_id=agent_id, is_background=is_background, sidechain_transcript_path=sidechain_transcript_path, abort_event=abort_event, initial_messages=initial_messages)

    async def start_background_subagent(
        self,
        definition: AgentDef,
        prompt: str,
        *,
        description: str,
        model_ref: str | None = None,
        initial_messages: list[MessageBase] | None = None,
    ) -> dict[str, Any]:
        return await self.supervisor.start_background_subagent(definition, prompt, description=description, model_ref=model_ref, initial_messages=initial_messages)

    def _capabilities(self) -> list[str]:
        caps = self.skill_registry.capabilities()
        if self.config.mcp_enabled:
            if self.mcp_manager.fastmcp_available:
                sources = self.mcp_manager.server_summaries()
                if sources:
                    parts = [f"{name}: {desc}" for name, desc in sources]
                    caps.append("MCP servers: " + "; ".join(parts))
                else:
                    caps.append("MCP configured (no servers connected yet)")
            else:
                caps.append("MCP configured but FastMCP is not installed; MCP calls will report dependency_missing")
        return caps

    async def _sync_mcp_tools_to_registry(self) -> list[str]:
        if not self.config.mcp_enabled or not self.mcp_manager.fastmcp_available:
            return []
        try:
            capabilities = await self.mcp_manager.discover()
        except Exception:
            return []
        added = register_mcp_tools_from_capabilities(self.registry, capabilities)
        ts_tool = self.registry.get("Tool_Search")
        if ts_tool and hasattr(ts_tool, "set_mcp_sources"):
            ts_tool.set_mcp_sources(self.mcp_manager.server_summaries())
        return added

    def _start_mcp_discovery_background(self) -> None:
        if not self.is_main_thread:
            return
        if not self.config.mcp_enabled or not self.mcp_manager.fastmcp_available:
            return
        if self._mcp_discovery_task is not None and not self._mcp_discovery_task.done():
            return
        try:
            self._mcp_discovery_task = asyncio.create_task(self._sync_mcp_tools_to_registry())
        except RuntimeError:
            self._mcp_discovery_task = None

    def _collect_mcp_discovery_background(self) -> None:
        task = self._mcp_discovery_task
        if task is None or not task.done():
            return
        self._mcp_discovery_task = None
        try:
            task.result()
        except Exception:
            return

    def model_protocol_label(self) -> str:
        if not self.model_ref:
            return "(none)"
        try:
            return self.model.protocol
        except Exception:
            return "(invalid)"

    def record_loaded_skill(self, name: str) -> None:
        if name not in self.loaded_skills:
            self.loaded_skills.add(name)
            self._save_snapshot()

    def activate_skill(self, name: str, prompt_body: str) -> None:
        self.active_skills[name] = prompt_body
        self._refresh_active_skill_message()

    def clear_active_skills(self) -> None:
        if not self.active_skills:
            return
        self.active_skills.clear()
        self._refresh_active_skill_message()

    def active_skill_names(self) -> list[str]:
        return list(self.active_skills)

    def refresh_skill_registry(self) -> None:
        self.skill_registry = load_skills(self.config.skill_roots, plugin_skills=self.config.plugin_skills, reader=self.services.reader)

    def unregister_skill_directory_tools(self, skill_name: str) -> list[str]:
        names = self._registered_skill_tools.pop(skill_name, [])
        for tool_name in names:
            self.registry.unregister(tool_name)
        return names

    def unregister_all_skill_directory_tools(self) -> None:
        for skill_name in list(self._registered_skill_tools):
            self.unregister_skill_directory_tools(skill_name)

    def register_skill_directory_tools(self, skill_name: str) -> list[str]:
        skill = self.skill_registry.get(skill_name)
        if skill is None or not skill.is_directory:
            return []
        self.unregister_skill_directory_tools(skill_name)
        names = register_skill_tools(skill, self.registry, self.services.reader)
        if names:
            self._registered_skill_tools[skill_name] = names
        return names

    async def invoke_skill(self, name: str, args: str = "") -> dict[str, Any]:
        skill = self.skill_registry.get(name)
        if skill is None:
            raise RuntimeError(f"Unknown skill: {name}")
        prompt = substitute_arguments(skill.prompt_body, args)
        self.record_loaded_skill(skill.name)
        self.activate_skill(skill.name, prompt)
        tool_names = self.register_skill_directory_tools(skill.name)
        if skill.mode == "inline":
            return {"status": "activated", "name": skill.name, "mode": skill.mode, "tools_registered": tool_names}
        definition = AgentDef(
            agent_type=f"skill-{skill.name}",
            when_to_use=skill.description,
            system_prompt="You are a focused skill executor. Complete the requested skill and return concise results.",
            tools=skill.allowed_tools or [],
            model=skill.model or "inherit",
            permission_mode="default",
            max_turns=50,
        )
        child_prompt = self._skill_fork_prompt(skill, prompt)
        result = await self.run_subagent(definition, child_prompt, model_ref=skill.model)
        return {
            "status": "completed",
            "name": skill.name,
            "mode": skill.mode,
            "tools_registered": tool_names,
            "result": result["content"],
            "agent_type": result["agent_type"],
            "stop_reason": result["stop_reason"],
        }

    def record_last_verification(self, *, command: str, exit_code: int | None) -> None:
        self.last_verification = {
            "command": command,
            "exit_code": exit_code,
            "timestamp": time.time(),
        }
        self._save_snapshot()

    def append_message(self, message: MessageBase, *, save_snapshot: bool = True) -> None:
        self.history.append_message(message, state=self if save_snapshot else None)

    def append_messages(self, messages: list[MessageBase], *, save_snapshot: bool = True) -> None:
        self.history.append_messages(messages, state=self if save_snapshot else None)

    def _append_compact_records(self, records: list[CompactRecordMessage]) -> None:
        self.append_messages(records)

    def _context_build_deps(self, hook_prompt_messages: list[str]) -> ContextBuildDeps:
        return ContextBuildDeps(
            session_id=self.session_id,
            cwd=self.effective_cwd,
            instruction_paths=self.config.instruction_paths,
            tool_names=[tool.name for tool in self.registry.list_tools()],
            permission_mode=self.permission_context.mode,
            plan_mode_state=self.plan_state,
            active_skills=dict(self.active_skills),
            team_name=self.team_name,
            team_role=self.team_role,
            capabilities=self._capabilities(),
            capability_index_sessions=self._capability_index_sessions,
            hook_prompt_messages=hook_prompt_messages,
            system_prompt=self.system_prompt,
            compact_config=self.config.compact,
            compact_state=self.compact_state,
            context_window=self.model.context_window or 128000,
            tool_schemas=self.registry.schemas_for_model(),
            summary_callback=self._summarize_context,
            is_main_thread=self.is_main_thread,
            protocol=self.model.protocol,
            project_state_dir=str(self.config.project_state_dir),
            task_list_id=self.task_list_id,
            task_store=self.services.task_store(self.config.project_state_dir),
            reader=self.services.reader,
            messages=list(self.messages),
            include_empty_singleton_attachments=True,
        )

    def _should_append_dynamic_attachment(self, attachment: Any) -> bool:
        text = str(getattr(attachment, "text", "")).strip()
        key = (getattr(attachment, "type", ""), getattr(attachment, "source", ""))
        if text:
            if key[0] in {"active_skills", "team_workflow", "plan_mode", "plan_mode_exit", "capability_index", "task_reminder"}:
                for message in reversed(self.messages):
                    if not isinstance(message, AttachmentMessage):
                        continue
                    if (message.attachment.type, message.attachment.source) != key:
                        continue
                    return message.attachment.text.strip() != text
            return True
        key = (getattr(attachment, "type", ""), getattr(attachment, "source", ""))
        for message in reversed(self.messages):
            if not isinstance(message, AttachmentMessage):
                continue
            if (message.attachment.type, message.attachment.source) != key:
                continue
            return bool(message.attachment.text.strip())
        return False

    def _inject_resume_gap_reminder(self) -> None:
        if not self.messages:
            return
        latest = max((msg.timestamp for msg in self.messages if isinstance(msg, MessageBase)), default=0.0)
        if latest <= 0 or time.time() - latest < 24 * 60 * 60:
            return
        reminder = UserMessage(
            (
                "This session is being resumed after more than 24 hours. "
                "Files in the workspace may have changed since the previous activity. "
                "Before relying on old file contents or making edits, re-read the relevant files."
            ),
            is_meta=True,
            origin="resume",
        )
        self.append_message(reminder, save_snapshot=False)

    def _inject_resume_memory_context(self) -> None:
        if not self.memory_manager:
            return
        memory = self.memory_manager.load_index_for_prompt()
        if not memory:
            return
        message = UserMessage(
            (
                "# Long-Term Memory\n\n"
                "The following memory index was loaded while resuming this session. "
                "Use it when relevant, and verify project facts against files before making edits.\n\n"
                + memory
            ),
            is_meta=True,
            origin="memory",
        )
        self.append_message(message, save_snapshot=False)

    def _schedule_memory_extraction(self) -> None:
        if not self.is_main_thread or not self.memory_manager:
            return
        try:
            task = schedule_memory_extraction(
                self.memory_manager,
                client_factory=lambda: self.services.model_factory(self.model),
                protocol=self.model.protocol,
                messages=self.messages,
            )
        except Exception:
            return
        if task is None:
            return
        self._memory_tasks.add(task)
        task.add_done_callback(lambda done: self._memory_tasks.discard(done))

    async def _summarize_context(self, compact_type: str, content: str) -> str:
        return await summarize_context(self, compact_type, content)

    def _append_session_state_metadata(self) -> None:
        self.history.append_session_state_metadata(self)

    def _save_snapshot(self) -> None:
        self.history.save_snapshot(self)

    def _refresh_active_skill_message(self, *, save_snapshot: bool = True) -> None:
        self._active_skill_message_uuid = None
        if save_snapshot:
            self._save_snapshot()

    def _inject_team_workflow_reminder(self, *, save_snapshot: bool = True) -> None:
        if save_snapshot:
            self._save_snapshot()

    def _skill_fork_prompt(self, skill: Any, prompt: str) -> str:
        if skill.context == "none":
            return prompt
        history = [msg for msg in self.messages if isinstance(msg, (UserMessage, AssistantMessage))]
        content_messages = [msg for msg in history if getattr(msg, "content", None)]
        if skill.context == "recent":
            relevant = content_messages[-5:]
            summary = []
            for message in relevant:
                role = "User" if isinstance(message, UserMessage) else "Assistant"
                text = text_from_blocks(message.content)[:300]
                if text:
                    summary.append(f"{role}: {text}")
            if not summary:
                return prompt
            return "## Recent conversation\n\n" + "\n\n".join(summary) + "\n\n" + prompt
        summary = []
        for message in content_messages:
            role = "User" if isinstance(message, UserMessage) else "Assistant"
            text = text_from_blocks(message.content)[:200]
            if not text:
                continue
            if len(text_from_blocks(message.content)) > 200:
                text += "..."
            summary.append(f"{role}: {text}")
        if not summary:
            return prompt
        return "## Previous conversation summary\n\n" + "\n\n".join(summary) + "\n\n" + prompt


def _clone_permission_context(ctx: ToolPermissionContext) -> ToolPermissionContext:
    return ToolPermissionContext(
        mode=ctx.mode,
        always_allow=[PermissionRule(**rule.__dict__) for rule in ctx.always_allow],
        always_deny=[PermissionRule(**rule.__dict__) for rule in ctx.always_deny],
        always_ask=[PermissionRule(**rule.__dict__) for rule in ctx.always_ask],
        should_avoid_permission_prompts=ctx.should_avoid_permission_prompts,
    )


def _runtime_teammate_definition(session: AgentSession, teammate_agent_type: str | None) -> AgentDef:
    if teammate_agent_type:
        definition = session.agent_loader.get(teammate_agent_type)
        if definition is not None:
            return definition
    return AgentDef(
        agent_type=teammate_agent_type or "fork",
        when_to_use="Runtime teammate definition",
        system_prompt=getattr(session, "system_prompt", ""),
        disallowed_tools=[],
        model="inherit",
        permission_mode=session.permission_context.mode,
        max_turns=session.team_max_turns,
        source="fork",
    )
