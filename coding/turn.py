from __future__ import annotations

from typing import TYPE_CHECKING, AsyncIterator

from bigcode.coding.context.budget import apply_tool_result_budget
from bigcode.coding.context.builder import build_context_for_api, build_dynamic_attachments
from bigcode.coding.context.messages import AttachmentMessage
from bigcode.coding.context.normalizer import tool_run_result_to_message
from bigcode.engine.events import AgentEvent, StatusEvent
from bigcode.engine.loop import ModelRequest, ToolBatch, ToolUse
from bigcode.coding.hooks import LifecycleEvent
from bigcode.models.messages import AssistantMessage, UserMessage, text_from_blocks
from bigcode.coding.tools.base import ToolRunResult

if TYPE_CHECKING:
    from .session import AgentSession


class CodingTurn:
    """Per-turn context, tool and persistence effects used by the generic loop."""

    def __init__(self, session: AgentSession) -> None:
        self.session = session
        self.session_id = session.session_id
        self._plan_reminders: set[tuple[str, str, str]] = set()

    async def begin(self, prompt: str) -> None:
        self.prompt = prompt
        session = self.session
        session.approval_cache.clear()
        session.compact_state.turn_index += 1
        if prompt:
            session.append_message(UserMessage(prompt))
        await session._run_hook_event(LifecycleEvent.TURN_START.value, message=prompt)

    async def prepare(self, step: int) -> AsyncIterator[AgentEvent | ModelRequest]:
        session = self.session
        session.compact_state.step_index = step
        session._collect_mcp_discovery_background()
        session.supervisor._inject_completed_subagent_notifications()
        session.supervisor._inject_team_notifications()
        await session._run_hook_event(LifecycleEvent.PRE_SEND.value, message=self.prompt)
        deps = session._context_build_deps(session.hook_engine.get_prompt_messages())
        for attachment in build_dynamic_attachments(deps):
            if not session._should_append_dynamic_attachment(attachment):
                continue
            if attachment.type == "plan_mode":
                key = (attachment.type, attachment.source, attachment.text)
                if key in self._plan_reminders:
                    continue
                self._plan_reminders.add(key)
            session.append_message(AttachmentMessage(attachment))

        yield StatusEvent(self.session_id, "compact_started", metadata={"step": step, "type": "auto"})
        messages = apply_tool_result_budget(session.messages, session.tool_budget_state, session.artifact_store)
        session._append_session_state_metadata()
        built = await build_context_for_api(messages, session._context_build_deps([]))
        result = built.compact_result
        yield StatusEvent(self.session_id, "compact_completed", metadata={
            "step": step, "type": "auto", "tokens_before": result.tokens_before,
            "tokens_after": result.tokens_after, "blocked": result.blocked,
        })
        session._append_compact_records(result.records_to_append)
        if result.blocked:
            yield StatusEvent(self.session_id, "context_compaction_blocked", metadata={
                "step": step, "tokens_after": result.tokens_after, "utilization_after": result.utilization_after,
            })
            raise RuntimeError(f"Context is too large after compaction ({result.utilization_after:.1%} of the model context window).")
        yield session.model_request(built.system_prompt, built.api_messages, session.registry.schemas_for_model())

    async def accept(self, message: AssistantMessage) -> None:
        await self.session._run_hook_event(LifecycleEvent.POST_RECEIVE.value, message=text_from_blocks(message.content))
        self.session.append_message(message)

    async def execute(self, calls: list[ToolUse]) -> AsyncIterator[AgentEvent | ToolBatch]:
        session = self.session
        ctx = session.make_tool_context()
        results = []
        async for item in session.runner.run_tool_uses(calls, ctx):
            if isinstance(item, ToolRunResult):
                results.append(item)
            else:
                yield item
        for result in results:
            session.append_message(tool_run_result_to_message(result))
        yield ToolBatch([r.metadata.get("unknown_tool") is True for r in results], ctx.force_turn_end)

    def cancel(self) -> None:
        self.session.abort_event.set()

    async def error(self, message: str) -> None:
        await self.session._run_hook_event(LifecycleEvent.ERROR.value, error=message)

    async def finish(self, message: str, *, completed: bool) -> None:
        if completed:
            self.session._schedule_memory_extraction()
        await self.session._run_hook_event(LifecycleEvent.TURN_END.value, message=message)
