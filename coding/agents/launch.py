from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Callable

from bigcode.coding.context.messages import SystemPromptMessage, UserMessage
from bigcode.coding.context.system_prompt import build_environment_context, build_system_prompt
from bigcode.coding.agents import AgentDef, ForkError, build_forked_messages, build_teammate_tools
from bigcode.coding.teams import AgentNameRegistry, BackendType, TeammateInfo
from bigcode.coding.worktree import build_worktree_notice

if TYPE_CHECKING:
    from ..session import AgentSession
    from bigcode.coding.tools.agent_tool import AgentToolInput

log = logging.getLogger(__name__)


def _resolve_model_ref(input_model: str | None, definition_model: str | None, parent_model_ref: str | None) -> str | None:
    if input_model and input_model != "inherit":
        return input_model
    if definition_model and definition_model != "inherit":
        return definition_model
    return parent_model_ref


TEAMMATE_ADDENDUM = (
    "\n\nIMPORTANT: You are running as an agent in a team.\n"
    "Just writing a response in text is not visible to others\n"
    "on your team - you MUST use the SendMessage tool.\n"
    "The user interacts primarily with the team lead.\n"
    "Your work is coordinated through the shared TaskList\n"
    "and teammate messaging. Start work with TaskUpdate(status=\"in_progress\") so the task is claimed for you, "
    "use TaskUpdate(status=\"completed\") when verified, "
    "and call TaskList after completing a task to find the next available item. "
    "Use SendMessage for discussion, blockers, and final integration details; "
    "do not use structured JSON messages as the primary status mechanism.\n\n"
    "You are working in an isolated Git worktree. "
    "Your current working directory and assigned worktree path are authoritative. "
    "All file paths you use MUST be relative to your current working directory. "
    "If the task mentions absolute paths from the lead workspace or a sibling worktree, translate them into your own worktree before reading or editing. "
    "Never write to the parent workspace or a sibling worktree. "
    "If your deliverable should enter the user's final result, you MUST make it git-integrable by committing it in your own worktree. "
    "Before committing, run `git status --short --ignored=matching`. "
    "Run `git add <files>` for all deliverables; if an ignored deliverable should be included, run `git add -f <files>`. "
    "Then run `git commit -m \"<clear message>\"`. "
    "If `git add` or `git commit` fails because the sandbox or linked `.git` metadata blocks writes, retry the same git add/git commit commands with `dangerously_disable_sandbox: true`. "
    "Before you finish, run `git branch --show-current`, `git log --oneline -n 3`, and `git status --short --ignored=matching`. "
    "Your final SendMessage to the lead MUST include these fixed fields: `status=completed|blocked`, `worktree_path`, `branch`, `head_commit`, `changed_files`, `git status`, `git log --oneline -n 3`, and whether you used `git add -f`. "
    "If there is no commit for a deliverable that should enter the user result, send `status=blocked` with the reason; do not claim completion. "
    "If `git status` fails, explicitly report that as a git metadata or sandbox visibility problem instead of skipping it."
)


def _build_teammate_runtime_preamble(parent_cwd: str, worktree_path: str) -> str:
    return (
        "[TEAMMATE RUNTIME]\n"
        f"Authoritative working directory: {worktree_path}\n"
        f"Lead or parent directory references may point at: {parent_cwd}\n"
        "Use the current worktree path as the source of truth.\n"
        "If the task mentions an absolute path from the parent workspace or a sibling worktree, translate it into your current worktree before reading or writing.\n"
        "Never edit files in the parent workspace or a sibling worktree.\n"
        "If your deliverable should enter the user's final result, you MUST commit it in your own worktree.\n"
        "Before committing, run `git status --short --ignored=matching`.\n"
        "Run `git add <files>` for all deliverables; if an ignored deliverable should be included, run `git add -f <files>`.\n"
        "Then run `git commit -m \"<clear message>\"`.\n"
        "If `git add` or `git commit` fails because the sandbox or linked `.git` metadata blocks writes, retry the same git add/git commit commands with `dangerously_disable_sandbox: true`.\n"
        "Before finishing, run `git branch --show-current`, `git log --oneline -n 3`, and `git status --short --ignored=matching`.\n"
        "Your final SendMessage to the lead MUST include these fixed fields: `status=completed|blocked`, `worktree_path`, `branch`, `head_commit`, `changed_files`, `git status`, `git log --oneline -n 3`, and whether you used `git add -f`.\n"
        "If there is no commit for a deliverable that should enter the user result, send `status=blocked` with the reason; do not claim completion.\n"
        "If `git status` fails, explicitly report that as a git metadata or sandbox visibility problem instead of skipping it.\n"
        "[/TEAMMATE RUNTIME]"
    )


class AgentLaunchService:
    def __init__(self, session: AgentSession, capabilities: Callable[[], list[str]]):
        self._session = session
        self._capabilities = capabilities

    def is_plan_agent(self, name: str) -> bool:
        definition = self._session.agent_loader.get(name)
        return bool(definition and definition.permission_mode == "plan")

    def agent_type_error(self, name: str) -> str | None:
        if self._session.agent_loader.get(name) is not None:
            return None
        return self._unknown_type(name, "Available types")

    def _unknown_type(self, name: str, label: str) -> str:
        available = ", ".join(t for t, _ in self._session.agent_loader.list_agents())
        return f"Unknown agent type: '{name}'. {label}: {available}"

    def _builtin(self, name: str, description: str) -> AgentDef:
        return AgentDef(
            agent_type=name,
            when_to_use=description,
            max_turns=getattr(self._session, "max_iterations", 50),
            permission_mode="auto",
        )

    async def launch(self, request: AgentToolInput) -> dict[str, object]:
        if request.team_name:
            return await self._launch_teammate(request, request.team_name)

        session = self._session
        definition = session.agent_loader.get(request.subagent_type) if request.subagent_type else None
        isolated = (definition.isolation if definition and definition.isolation else request.isolation) == "worktree"
        if isolated and session.worktree_manager is None:
            raise RuntimeError("Worktree isolation is not available: WorktreeManager not configured.")
        initial_messages = None
        if definition is None:
            if request.subagent_type:
                label = "Available" if isolated else "Available types"
                raise RuntimeError(self._unknown_type(request.subagent_type, label))
            if isolated:
                definition = self._builtin("worktree-agent", "Isolated worktree agent")
            else:
                if not getattr(session.config, "fork_enabled", False):
                    raise RuntimeError(
                        "Fork mode is not enabled. "
                        "Set 'fork_enabled: true' in config.yaml to use fork, "
                        "or specify a subagent_type parameter."
                    )
                try:
                    initial_messages = build_forked_messages(session.messages, request.prompt)
                except ForkError as exc:
                    raise RuntimeError(str(exc)) from exc
                definition = self._builtin("fork", "Forked from parent agent")
        if isolated and definition.isolation != "worktree":
            definition = replace(definition, isolation="worktree")

        description = request.description.strip()[:120]
        if request.run_in_background or definition.background or initial_messages is not None:
            state = await session.start_background_subagent(
                definition, request.prompt, description=description, model_ref=request.model, initial_messages=initial_messages
            )
            return {
                "status": "async_launched",
                "agent_id": state["agent_id"],
                "subagent_id": state.get("subagent_id"),
                "agent_type": definition.agent_type,
                "description": state.get("description", description),
                "prompt": state.get("prompt", request.prompt),
                "output_file": state.get("output_file"),
                "transcript_path": state.get("transcript_path"),
            }

        result = await session.run_subagent(definition, request.prompt, model_ref=request.model)
        response: dict[str, object] = {"agent_id": result["agent_id"], "agent_type": result["agent_type"]}
        if result.get("status") == "async_launched":
            transcript = result.get("transcript_path") or result.get("sidechain_transcript_path")
            response.update(
                status="async_launched",
                subagent_id=result.get("subagent_id"),
                description=description,
                prompt=request.prompt,
                output_file=transcript,
                transcript_path=transcript,
                partial_result=result.get("content", ""),
            )
            if isolated:
                return response
        else:
            content = result["content"]
            if isolated:
                content = content or "(sub-agent returned no output)"
                response["transcript_path"] = result["sidechain_transcript_path"]
            response.update(status="completed", result=content, stop_reason=result["stop_reason"])
        for field in ("total_tool_use_count", "total_duration_ms", "total_tokens"):
            response[field] = result.get(field, 0)
        return response

    async def _launch_teammate(self, request: AgentToolInput, team_name: str) -> dict[str, object]:
        session = self._session
        if getattr(session, "team_role", None) == "teammate":
            raise RuntimeError("Teammates cannot spawn additional team members.")

        team_manager = session.team_manager
        if team_manager is None:
            raise RuntimeError("TeamManager not configured.")

        worktree_manager = session.worktree_manager
        if worktree_manager is None:
            raise RuntimeError("WorktreeManager not configured for team spawn.")

        team = team_manager.get_team(team_name)
        if team is None:
            raise RuntimeError(f"Team '{team_name}' not found. Create it first with TeamCreate.")

        base_name = request.name or request.subagent_type or "worker"
        existing_names = {m.name for m in team.members}
        teammate_name = base_name
        if teammate_name in existing_names:
            counter = 2
            while f"{base_name}-{counter}" in existing_names:
                counter += 1
            teammate_name = f"{base_name}-{counter}"

        if request.subagent_type:
            definition = session.agent_loader.get(request.subagent_type)
            if definition is None:
                raise RuntimeError(self._unknown_type(request.subagent_type, "Available"))
        else:
            if getattr(session.config, "fork_enabled", False):
                # Preserve the nested-fork guard; teammates receive a fresh runtime preamble.
                build_forked_messages(session.messages, request.prompt)
            definition = self._builtin("teammate", "Team member")

        wt_name = f"team-{team.name}/{teammate_name}"
        try:
            wt = await worktree_manager.create(wt_name, "HEAD")
        except Exception as e:
            raise RuntimeError(f"Failed to create worktree for teammate: {e}") from e

        backend = team_manager.detect_backend(
            getattr(session.config, "teammate_mode", ""),
            not getattr(session, "non_interactive", True),
        )

        agent_id = f"teammate_{teammate_name}"

        teammate_registry = build_teammate_tools(
            parent_registry=session.registry,
            team_manager=team_manager,
            team_name=team.name,
            agent_id=agent_id,
            agent_name=teammate_name,
            backend_type=backend.value,
            definition=definition,
        )

        instructions = (definition.system_prompt or "") + TEAMMATE_ADDENDUM

        AgentNameRegistry.instance().register(teammate_name, agent_id)

        member = TeammateInfo(
            name=teammate_name,
            agent_id=agent_id,
            agent_type=definition.agent_type,
            model=request.model or definition.model,
            worktree_path=wt.path,
            backend_type=backend.value,
            is_active=True,
        )
        team_manager.register_member(team.name, member)

        result: dict[str, object] = {
            "status": "teammate_started",
            "team_name": team.name,
            "task_list_id": team.name,
            "agent_id": agent_id,
            "agent_type": definition.agent_type,
            "backend": backend.value,
            "worktree_path": wt.path,
        }
        prompt = _build_teammate_runtime_preamble(str(session.effective_cwd), wt.path)
        if request.prompt.strip():
            prompt += f"\n\n{request.prompt}"
        if backend in (BackendType.TMUX, BackendType.ITERM2):
            result.update(self._spawn_pane_teammate(request, team.name, member, backend, prompt))
            return result

        from bigcode.coding.teams.spawn_inprocess import spawn_inprocess_teammate

        model_ref = _resolve_model_ref(request.model, definition.model, session.model_ref)
        child_config = replace(
            session.config,
            cwd=Path(wt.path),
            workspace_roots=[Path(wt.path)],
            permission_context=replace(session.permission_context, mode="auto"),
        )
        child_system_prompt = build_system_prompt(
            cwd=child_config.cwd,
            repo_root=session.config.repo_root,
            tool_names=[tool.name for tool in teammate_registry.list_tools()],
            instruction_paths=child_config.instruction_paths,
            role_instruction=instructions,
            permission_mode="auto",
            memory_content="",
            reader=session.services.reader,
        ).render()

        worktree_notice = build_worktree_notice(str(session.effective_cwd), wt.path)
        child_initial_messages = [
            SystemPromptMessage(child_system_prompt),
            UserMessage(
                build_environment_context(
                    config=child_config,
                    registry=teammate_registry,
                    model_ref=model_ref,
                    capabilities=self._capabilities() or [],
                    reader=session.services.reader,
                ),
                is_meta=True,
                origin="environment",
            ),
            UserMessage(worktree_notice, is_meta=True, origin="worktree"),
        ]
        child = session.create_child(
            child_config,
            session_id=agent_id,
            model_ref=model_ref,
            registry=teammate_registry,
            non_interactive=True,
            abort_event=Event(),
            system_instruction=instructions,
            is_main_thread=False,
            initial_messages=child_initial_messages,
        )
        child.worktree_manager = worktree_manager
        child.task_list_id = child.team_name = team.name
        child.teammate_name = teammate_name
        child.team_role = "teammate"
        child.set_effective_cwd(Path(wt.path), include_workspace_root=True)
        handle = spawn_inprocess_teammate(
            agent=child,
            prompt=prompt,
            team_name=team.name,
            teammate_name=teammate_name,
            agent_id=agent_id,
            mailbox=team_manager.get_mailbox(team.name),
            lead_agent_id=session.session_id,
            manager=team_manager,
        )
        team_manager.register_inprocess_handle(agent_id, handle)
        return result

    def _spawn_pane_teammate(
        self,
        request: AgentToolInput,
        team_name: str,
        member: TeammateInfo,
        backend: BackendType,
        prompt: str,
    ) -> dict[str, object]:
        session = self._session
        manager = session.team_manager
        mailbox_dir = str(manager.team_dir(team_name) / "mailbox") if manager.get_mailbox(team_name) else ""
        state_dir = session.config.project_state_dir
        prompt_file = state_dir / "team-prompts" / f"{member.agent_id}.txt"
        transcript_path = state_dir / "transcripts" / f"{member.agent_id}.jsonl"
        panes = session.services.panes
        panes.stage_prompt(prompt_file, prompt, transcript_path)
        try:
            pane = panes.spawn(
                backend.value,
                team_name=team_name,
                teammate_name=member.name,
                agent_id=member.agent_id,
                worktree_path=member.worktree_path,
                prompt="",
                prompt_file=str(prompt_file),
                agent_type=request.subagent_type or "",
                model=request.model or "",
                mailbox_dir=mailbox_dir,
                transcript_path=str(transcript_path),
                repo_root=str(session.config.repo_root),
                project_state_dir=str(state_dir),
                task_list_id=team_name,
                permission_mode="auto",
                max_turns=getattr(session, "team_max_turns", None),
            )
            if backend == BackendType.TMUX:
                manager.register_pane_id(member.agent_id, pane.pane_id)
        except Exception as exc:
            log.warning("Pane spawn failed: %s", exc)
            raise RuntimeError(
                f"Pane spawn failed ({exc}), teammate not started. Retry or set teammate_mode to in-process."
            ) from exc
        return {
            "agent_type": request.subagent_type or "",
            "prompt_file": str(prompt_file),
            "transcript_path": str(transcript_path),
        }
