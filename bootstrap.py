"""Compose the local runtime without coupling the turn engine to an interface."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from bigcode.coding.session import AgentSession as Session
from bigcode.coding.services import ModelFactory, SessionServices
from bigcode.coding.config import RuntimeConfig
from bigcode.coding.snapshot import SessionListItem
from bigcode.coding.context.messages import MessageBase
from bigcode.connections.mcp import McpClientManager
from bigcode.connections.storage.artifacts import FileArtifactStore
from bigcode.connections.storage.plan import PlanStore
from bigcode.connections.storage.session_files import SessionFileStore
from bigcode.connections.storage.tasks import TaskStore
from bigcode.connections.storage.teams import TeamFileStore
from bigcode.connections.storage.memory import open_memory_store
from bigcode.connections.fs import LocalFileOperations, LocalFileReader
from bigcode.connections.http import HttpxOperations
from bigcode.connections.process.local import LocalProcessRunner
from bigcode.connections.process.panes import TerminalPanes
from bigcode.connections.process.sandbox import HostSandbox
from bigcode.connections.process.backend_detect import detect_backend
from bigcode.models import create_client
from bigcode.models.events import StreamEnd, TextDelta, ThinkingComplete, ToolCallComplete, ToolCallStart
from bigcode.models.messages import TextBlock, ThinkingBlock, ToolUseBlock
from bigcode.coding.tools import ToolRegistry
from bigcode.connections.diagnostics import probe_provider
from bigcode.connections.git import WorktreeManager, count_worktree_changes


async def _handle_command(session: Session, line: str) -> bool:
    from bigcode.modes.repl import BigCodeRepl

    return await BigCodeRepl(session).handle_command(line)


class AgentSession(Session):
    def __init__(
        self,
        config: RuntimeConfig,
        *,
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
        model_factory: ModelFactory = create_client,
        mcp_manager: McpClientManager | None = None,
    ) -> None:
        mcp = mcp_manager if mcp_manager is not None else McpClientManager(
            config.mcp_servers, enabled=config.mcp_enabled, log_dir=config.project_state_dir / "mcp-logs",
        )
        worktree = WorktreeManager(
            repo_root=str(config.repo_root), project_state_dir=str(config.project_state_dir),
            symlink_directories=config.worktree_symlink_directories,
        )

        def open_client(model):
            client = model_factory(model)
            return client if hasattr(client, "stream") else _CompleteClientAdapter(client)

        def child_factory(child_config: RuntimeConfig, **options: Any) -> AgentSession:
            return AgentSession(child_config, model_factory=model_factory, mcp_manager=mcp, **options)

        interaction = {}
        if not non_interactive:
            from bigcode.ui.interaction import approve_tool, approve_plan, ask_questions

            interaction = dict(approval=approve_tool, plan_approval=approve_plan, question=ask_questions)
        services = SessionServices(
            model_factory=open_client, worktree=worktree, mcp=mcp, files=SessionFileStore(), artifact_store=FileArtifactStore, plan_store=PlanStore, task_store=TaskStore, team_files=TeamFileStore(), memory_store=open_memory_store, reader=LocalFileReader(), fs=LocalFileOperations(), process=LocalProcessRunner(), http=HttpxOperations(), panes=TerminalPanes(), sandbox=HostSandbox(), worktree_changes=count_worktree_changes, probe_provider=probe_provider, detect_backend=detect_backend, owns_mcp=mcp_manager is None,
            child_factory=child_factory, command=_handle_command, **interaction,
        )
        super().__init__(
            config, services=services, session_id=session_id, model_ref=model_ref, registry=registry,
            non_interactive=non_interactive, transcript_path=transcript_path,
            persist_snapshot=persist_snapshot, load_transcript=load_transcript, abort_event=abort_event,
            system_instruction=system_instruction, is_main_thread=is_main_thread, initial_messages=initial_messages,
        )


def open_mcp(config: RuntimeConfig) -> McpClientManager:
    return McpClientManager(config.mcp_servers, enabled=config.mcp_enabled, log_dir=config.project_state_dir / "mcp-logs")


def list_sessions(config: RuntimeConfig) -> list[SessionListItem]:
    return SessionFileStore().list(config.project_state_dir)


class _CompleteClientAdapter:

    def __init__(self, client: Any) -> None:
        self.client = client

    async def stream(
        self,
        system_prompt: str,
        messages: list[Any],
        tools: list[dict[str, Any]] | None = None,
    ) -> Any:
        response = await self.client.complete(system_prompt, messages, tools or [])
        usage = response.message.usage or {}
        for block in response.message.content:
            if isinstance(block, TextBlock):
                yield TextDelta(text=block.text)
            elif isinstance(block, ThinkingBlock):
                yield ThinkingComplete(thinking=block.thinking, signature=block.signature)
            elif isinstance(block, ToolUseBlock):
                yield ToolCallStart(id=block.id, name=block.name)
                yield ToolCallComplete(id=block.id, name=block.name, input=block.input)
        yield StreamEnd(
            stop_reason=response.message.stop_reason,
            input_tokens=usage.get("input_tokens", 0) if isinstance(usage.get("input_tokens"), int) else 0,
            output_tokens=usage.get("output_tokens", 0) if isinstance(usage.get("output_tokens"), int) else 0,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )
