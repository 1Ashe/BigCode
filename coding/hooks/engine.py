from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from bigcode.coding.ports import HttpOperations, ProcessRunner

from .events import LifecycleEvent
from .executors import execute_action
from .models import Hook, HookContext, ToolRejectedError

log = logging.getLogger(__name__)


@dataclass
class HookNotification:
    hook_id: str
    event: str
    output: str
    success: bool


class HookEngine:
    def __init__(self, hooks: list[Hook] | None = None, *, runner: ProcessRunner, http: HttpOperations) -> None:
        self.hooks: list[Hook] = hooks or []
        self._runner = runner
        self._http = http
        self._pending: set[asyncio.Task[None]] = set()
        self._prompt_messages: list[str] = []
        self._notifications: list[HookNotification] = []

    def find_matching_hooks(self, event: str, ctx: HookContext) -> list[Hook]:
        matched: list[Hook] = []
        for hook in self.hooks:
            if hook.event != event:
                continue
            if not hook.should_run():
                continue
            if hook.condition is not None and not hook.condition.evaluate(ctx):
                continue
            matched.append(hook)
        return matched

    async def run_hooks(self, event: str, ctx: HookContext) -> None:
        ctx.event_name = ctx.event_name or event
        matched = self.find_matching_hooks(event, ctx)
        for hook in matched:
            hook.mark_executed()
            if hook.async_exec:
                task = asyncio.create_task(self._run_single(hook, ctx))
                self._pending.add(task)
                task.add_done_callback(self._pending.discard)
            else:
                await self._run_single(hook, ctx)

    async def run_pre_tool_hooks(self, ctx: HookContext) -> ToolRejectedError | None:
        ctx.event_name = ctx.event_name or LifecycleEvent.PRE_TOOL_USE.value
        matched = self.find_matching_hooks(LifecycleEvent.PRE_TOOL_USE.value, ctx)
        for hook in matched:
            hook.mark_executed()
            try:
                result = await execute_action(hook.action, ctx, self._runner, self._http)
                self._notifications.append(
                    HookNotification(
                        hook_id=hook.id,
                        event=LifecycleEvent.PRE_TOOL_USE.value,
                        output=result.output,
                        success=result.success,
                    )
                )
                if hook.action.type == "prompt" and result.success:
                    self._prompt_messages.append(result.output)
                if hook.reject:
                    return ToolRejectedError(tool=ctx.tool_name, reason=result.output, hook_id=hook.id)
                if not result.success:
                    log.warning("Hook '%s' action failed: %s", hook.id, result.output)
            except Exception as exc:
                log.warning("Hook '%s' execution error: %s", hook.id, exc)
                self._notifications.append(
                    HookNotification(hook_id=hook.id, event=LifecycleEvent.PRE_TOOL_USE.value, output=str(exc), success=False)
                )
        return None

    async def _run_single(self, hook: Hook, ctx: HookContext) -> None:
        try:
            result = await execute_action(hook.action, ctx, self._runner, self._http)
            if hook.action.type == "prompt" and result.success:
                self._prompt_messages.append(result.output)
            self._notifications.append(
                HookNotification(hook_id=hook.id, event=hook.event, output=result.output, success=result.success)
            )
            if not result.success:
                log.warning("Hook '%s' action failed: %s", hook.id, result.output)
        except Exception as exc:
            log.warning("Hook '%s' execution error: %s", hook.id, exc)
            self._notifications.append(HookNotification(hook_id=hook.id, event=hook.event, output=str(exc), success=False))

    async def close(self) -> None:
        await asyncio.gather(*self._pending, return_exceptions=True)

    def get_prompt_messages(self) -> list[str]:
        messages = list(self._prompt_messages)
        self._prompt_messages.clear()
        return messages

    def drain_notifications(self) -> list[HookNotification]:
        notifications = list(self._notifications)
        self._notifications.clear()
        return notifications
