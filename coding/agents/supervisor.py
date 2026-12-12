from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bigcode.engine.events import StreamEvent, ToolCompleted, TurnCompleted
from bigcode.coding.context.messages import AssistantMessage, UserMessage, MessageBase
from bigcode.coding.agents import AgentDef, RunningSubagent, resolve_agent_tools, format_task_notification
from bigcode.coding.agents.task_manager import RUNNING_SUBAGENT_DONE
from bigcode.models.ids import new_id
from bigcode.coding.worktree import build_worktree_notice, generate_worktree_name
from ..workspace import _config_with_runtime_paths

if TYPE_CHECKING:
    from ..session import AgentSession


AUTO_BACKGROUND_AFTER_SECONDS = 120.0


def _resolve_model_ref(input_model: str | None, definition_model: str | None, parent_model_ref: str) -> str:
    if input_model and input_model != "inherit":
        return input_model
    if definition_model and definition_model != "inherit":
        return definition_model
    return parent_model_ref


def _total_tokens(messages: list[MessageBase]) -> int:
    total = 0
    for message in messages:
        if not isinstance(message, AssistantMessage):
            continue
        for value in message.usage.values():
            if isinstance(value, int):
                total += value
    return total


def _resolve_subagent_permission_mode(parent_mode: str, definition: AgentDef) -> str:
    if parent_mode in {"bypassPermissions", "acceptEdits", "auto"}:
        return parent_mode
    return definition.permission_mode if definition.permission_mode != "default" else "auto"


class AgentSupervisor:
    def __init__(self, parent: AgentSession) -> None:
        self.parent = parent
        self.producers: set[asyncio.Task] = set()

    async def close(self) -> None:
        tasks = list(self.producers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.parent.task_manager.cancel_all()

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
        running = await self.start_running_subagent(
            definition,
            prompt,
            model_ref=model_ref,
            agent_id=agent_id,
            is_background=is_background,
            sidechain_transcript_path=sidechain_transcript_path,
            abort_event=abort_event,
            initial_messages=initial_messages,
        )
        return await self._consume_running_subagent_foreground(
            running,
            definition,
            description=prompt.strip()[:120],
        )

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
        if definition.isolation == "worktree":
            return await self._start_running_subagent_with_worktree(
                definition,
                prompt,
                model_ref=model_ref,
                agent_id=agent_id,
                is_background=is_background,
                sidechain_transcript_path=sidechain_transcript_path,
                abort_event=abort_event,
                initial_messages=initial_messages,
            )

        child_agent_id = agent_id or new_id(f"subagent_{definition.agent_type}")
        transcript_path = sidechain_transcript_path or self.parent.config.project_state_dir / "transcripts" / f"{child_agent_id}.jsonl"
        child_abort_event = abort_event or (threading.Event() if is_background else self.parent.abort_event)
        child = self.parent.create_child(
            self.parent.config,
            session_id=child_agent_id,
            model_ref=_resolve_model_ref(model_ref, definition.model, self.parent.model_ref),
            registry=resolve_agent_tools(self.parent.registry, definition, is_background=is_background),
            non_interactive=True,
            transcript_path=transcript_path,
            persist_snapshot=False,
            load_transcript=False,
            abort_event=child_abort_event,
            system_instruction=definition.system_prompt,
            is_main_thread=False,
            initial_messages=initial_messages,
        )
        self._configure_child_subagent(child, definition)

        return self._make_running_subagent(
            definition,
            prompt,
            child=child,
            agent_id=child_agent_id,
            abort_event=child_abort_event,
            sidechain_transcript_path=transcript_path,
            run_prompt="" if initial_messages is not None else prompt,
        )

    async def _start_running_subagent_with_worktree(
        self,
        definition: AgentDef,
        prompt: str,
        *,
        model_ref: str | None,
        agent_id: str | None,
        is_background: bool,
        sidechain_transcript_path: Path | None,
        abort_event: threading.Event | None,
        initial_messages: list[MessageBase] | None,
    ) -> RunningSubagent:
        wt_name = generate_worktree_name()
        wt = await self.parent.worktree_manager.create(wt_name, "HEAD")
        child_agent_id = agent_id or new_id(f"subagent_{definition.agent_type}")
        worktree_notice = build_worktree_notice(str(self.parent.effective_cwd), wt.path)
        child_prompt = f"{worktree_notice}\n\n{prompt}"
        transcript_path = sidechain_transcript_path or self.parent.config.project_state_dir / "transcripts" / f"{child_agent_id}.jsonl"
        child_initial_messages = (
            [*initial_messages, UserMessage(worktree_notice, is_meta=True, origin="worktree")]
            if initial_messages is not None
            else None
        )

        child_config = _config_with_runtime_paths(self.parent.config, Path(wt.path), [Path(wt.path)])
        child_abort_event = abort_event or (threading.Event() if is_background else self.parent.abort_event)
        child = self.parent.create_child(
            child_config,
            session_id=child_agent_id,
            model_ref=_resolve_model_ref(model_ref, definition.model, self.parent.model_ref),
            registry=resolve_agent_tools(self.parent.registry, definition, is_background=is_background),
            non_interactive=True,
            transcript_path=transcript_path,
            persist_snapshot=False,
            load_transcript=False,
            abort_event=child_abort_event,
            system_instruction=definition.system_prompt,
            is_main_thread=False,
            initial_messages=child_initial_messages,
        )
        child.worktree_manager = self.parent.worktree_manager
        child.set_effective_cwd(Path(wt.path), include_workspace_root=True, save_snapshot=False)
        self._configure_child_subagent(child, definition)

        async def transform_turn_completed(event: TurnCompleted) -> TurnCompleted:
            cleanup = await self.parent.worktree_manager.auto_cleanup(wt_name, wt.head_commit)
            if cleanup.kept:
                assistant_text = (
                    event.assistant_text.rstrip()
                    + f"\n\n[Worktree kept at {cleanup.path} on branch {cleanup.branch}]"
                ).lstrip()
                return replace(event, assistant_text=assistant_text)
            return event

        async def cleanup_on_error() -> None:
            await self.parent.worktree_manager.auto_cleanup(wt_name, wt.head_commit)

        return self._make_running_subagent(
            definition,
            prompt,
            child=child,
            agent_id=child_agent_id,
            abort_event=child_abort_event,
            sidechain_transcript_path=transcript_path,
            run_prompt=child_prompt if initial_messages is None else "",
            transform_turn_completed=transform_turn_completed,
            cleanup_on_error=cleanup_on_error,
        )

    def _configure_child_subagent(self, child: "AgentSession", definition: AgentDef) -> None:
        child.permission_context.mode = _resolve_subagent_permission_mode(self.parent.permission_context.mode, definition)
        child.task_list_id = self.parent.task_list_id
        child.plan_store = self.parent.plan_store
        child.skill_registry = self.parent.skill_registry
        child._capability_index_sessions = self.parent._capability_index_sessions
        child.read_file_state = self.parent.read_file_state.clone()

    def _make_running_subagent(
        self,
        definition: AgentDef,
        prompt: str,
        *,
        child: "AgentSession",
        agent_id: str,
        abort_event: threading.Event,
        sidechain_transcript_path: Path,
        run_prompt: str,
        transform_turn_completed: Any | None = None,
        cleanup_on_error: Any | None = None,
    ) -> RunningSubagent:
        running = RunningSubagent(
            agent_id=agent_id,
            agent_type=definition.agent_type,
            agent=child,
            prompt=prompt,
            events=asyncio.Queue(),
            producer_task=None,
            abort_event=abort_event,
            sidechain_transcript_path=sidechain_transcript_path,
        )

        async def produce() -> None:
            try:
                async for event in child.run_turn_stream(run_prompt, max_steps=definition.max_turns):
                    if isinstance(event, ToolCompleted):
                        running.tool_use_count += 1
                    elif isinstance(event, StreamEvent):
                        running.partial_text += event.text
                    elif isinstance(event, TurnCompleted):
                        if transform_turn_completed is not None:
                            event = await transform_turn_completed(event)
                        running.partial_text = event.assistant_text
                        running.stop_reason = event.stop_reason
                    await running.events.put(event)
                self._merge_child_written_snapshots(child)
            except asyncio.CancelledError:
                running.stop_reason = "cancelled"
                if cleanup_on_error is not None:
                    await cleanup_on_error()
                raise
            except BaseException as exc:
                running.exception = exc
                running.stop_reason = "error"
                if cleanup_on_error is not None:
                    await cleanup_on_error()
            finally:
                try:
                    await child.close_resources()
                finally:
                    await running.events.put(RUNNING_SUBAGENT_DONE)

        running.producer_task = asyncio.create_task(produce())
        self.producers.add(running.producer_task)
        running.producer_task.add_done_callback(self.producers.discard)
        return running

    async def _consume_running_subagent_foreground(
        self,
        running: RunningSubagent,
        definition: AgentDef,
        *,
        description: str,
    ) -> dict[str, Any]:
        timeout = float(getattr(self.parent, "subagent_auto_background_after_seconds", AUTO_BACKGROUND_AFTER_SECONDS))
        deadline = time.monotonic() + timeout if timeout > 0 else None
        try:
            while True:
                try:
                    if deadline is None:
                        item = await running.events.get()
                    else:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return self._adopt_running_subagent(running, definition, description)
                        item = await asyncio.wait_for(running.events.get(), timeout=remaining)
                except asyncio.TimeoutError:
                    return self._adopt_running_subagent(running, definition, description)

                if item is RUNNING_SUBAGENT_DONE:
                    break
            if running.producer_task is not None:
                await running.producer_task
            if running.exception is not None:
                raise running.exception
            return {
                "agent_id": running.agent_id,
                "agent_type": running.agent_type,
                "content": running.partial_text,
                "total_tool_use_count": running.tool_use_count,
                "total_duration_ms": int((time.perf_counter() - running.started_at) * 1000),
                "total_tokens": _total_tokens(running.agent.messages),
                "stop_reason": running.stop_reason,
                "sidechain_transcript_path": str(running.sidechain_transcript_path),
            }
        except asyncio.CancelledError:
            if running.producer_task is not None and not running.producer_task.done():
                return self._adopt_running_subagent(running, definition, description)
            raise

    def _adopt_running_subagent(
        self,
        running: RunningSubagent,
        definition: AgentDef,
        description: str,
    ) -> dict[str, Any]:
        self._switch_running_subagent_to_background_tools(running, definition)
        task_id = self.parent.task_manager.adopt_running(
            running,
            name=description or definition.agent_type,
            partial_result=running.partial_text,
        )
        return {
            "status": "async_launched",
            "agent_id": task_id,
            "subagent_id": running.agent_id,
            "agent_type": running.agent_type,
            "content": running.partial_text,
            "total_tool_use_count": running.tool_use_count,
            "total_duration_ms": int((time.perf_counter() - running.started_at) * 1000),
            "total_tokens": _total_tokens(running.agent.messages),
            "stop_reason": running.stop_reason,
            "sidechain_transcript_path": str(running.sidechain_transcript_path),
            "transcript_path": str(running.sidechain_transcript_path),
        }

    def _switch_running_subagent_to_background_tools(
        self,
        running: RunningSubagent,
        definition: AgentDef,
    ) -> None:
        registry = resolve_agent_tools(self.parent.registry, definition, is_background=True)
        running.agent.registry = registry
        running.agent.runner.registry = registry

    async def start_background_subagent(
        self,
        definition: AgentDef,
        prompt: str,
        *,
        description: str,
        model_ref: str | None = None,
        initial_messages: list[MessageBase] | None = None,
    ) -> dict[str, Any]:
        running = await self.start_running_subagent(
            definition,
            prompt,
            model_ref=model_ref,
            is_background=True,
            abort_event=threading.Event(),
            initial_messages=initial_messages,
        )
        task_id = self.parent.task_manager.launch_running(running, name=description)
        return {
            "status": "async_launched",
            "agent_id": task_id,
            "subagent_id": running.agent_id,
            "agent_type": running.agent_type,
            "description": description,
            "prompt": prompt,
            "output_file": str(running.sidechain_transcript_path),
            "transcript_path": str(running.sidechain_transcript_path),
        }


    def _inject_completed_subagent_notifications(self) -> None:
        injected = False
        for task in self.parent.task_manager.poll_completed():
            notification = format_task_notification(task)
            message = UserMessage(notification, is_meta=True, origin="task-notification")
            self.parent.append_message(message, save_snapshot=False)
            injected = True
        if injected:
            self.parent._save_snapshot()

    def _inject_team_notifications(self) -> None:
        injected = False
        if self.parent.team_role == "lead":
            for notification in self.parent.team_manager.drain_lead_mailbox():
                message = UserMessage(notification, is_meta=True, origin="team-notification")
                self.parent.append_message(message, save_snapshot=False)
                injected = True
        elif self.parent.team_name and self.parent.teammate_name:
            mailbox = self.parent.team_manager.get_mailbox(self.parent.team_name)
            if mailbox:
                msgs = mailbox.consume(self.parent.session_id)
                if msgs:
                    parts = [f'<team-notification team="{self.parent.team_name}">']
                    for m in msgs:
                        parts.append(f"from={m.from_agent}: {m.content}")
                    parts.append("</team-notification>")
                    notification = "\n".join(parts)
                    message = UserMessage(notification, is_meta=True, origin="team-mailbox")
                    self.parent.append_message(message, save_snapshot=False)
                    injected = True
        if injected:
            self.parent._save_snapshot()

    def _merge_child_written_snapshots(self, child: "AgentSession") -> None:
        for snapshot in child.read_file_state.snapshots():
            if snapshot.source == "write":
                self.parent.read_file_state.merge_written_snapshot(snapshot.path, snapshot)
