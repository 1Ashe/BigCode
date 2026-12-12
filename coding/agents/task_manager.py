from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from bigcode.engine.events import AgentEvent
    from bigcode.coding.session import AgentSession

log = logging.getLogger(__name__)


RUNNING_SUBAGENT_DONE = object()


@dataclass
class ProgressInfo:
    tool_call_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    last_activity: str = ""


@dataclass
class BackgroundTask:
    id: str
    name: str
    agent: AgentSession
    task: str
    agent_id: str = ""
    agent_type: str = ""
    status: str = "running"
    result: str = ""
    start_time: float = field(default_factory=time.monotonic)
    end_time: float | None = None
    cancel: Callable[[], None] | None = None
    progress: ProgressInfo = field(default_factory=ProgressInfo)
    running: RunningSubagent | None = None
    sidechain_transcript_path: str | None = None
    stop_reason: str | None = None


@dataclass
class RunningSubagent:
    agent_id: str
    agent_type: str
    agent: AgentSession
    prompt: str
    events: asyncio.Queue[Any]
    producer_task: asyncio.Task[None] | None
    abort_event: threading.Event
    started_at: float = field(default_factory=time.perf_counter)
    partial_text: str = ""
    tool_use_count: int = 0
    stop_reason: str | None = None
    sidechain_transcript_path: Path | None = None
    exception: BaseException | None = None


class TaskManager:
    def __init__(self) -> None:
        self._tasks: dict[str, BackgroundTask] = {}
        self._notify_queue: asyncio.Queue[str] = asyncio.Queue()
        self._async_tasks: dict[str, asyncio.Task[None]] = {}

    def launch(
        self,
        agent: AgentSession,
        task: str,
        name: str = "",
        fork_conversation: Any = None,
    ) -> str:
        task_id = uuid.uuid4().hex[:8]
        bg = BackgroundTask(
            id=task_id,
            name=name or task_id,
            agent=agent,
            task=task,
            agent_id=getattr(agent, "session_id", ""),
        )
        self._tasks[task_id] = bg

        async_task = asyncio.create_task(
            self._run_background(task_id, fork_conversation)
        )
        self._async_tasks[task_id] = async_task

        bg.cancel = async_task.cancel
        return task_id

    def launch_running(
        self,
        running: RunningSubagent,
        *,
        name: str = "",
        partial_result: str = "",
    ) -> str:
        task_id = uuid.uuid4().hex[:8]
        bg = BackgroundTask(
            id=task_id,
            name=name or running.agent_type or task_id,
            agent=running.agent,
            task=running.prompt,
            agent_id=running.agent_id,
            agent_type=running.agent_type,
            result=partial_result or running.partial_text,
            start_time=running.started_at,
            running=running,
            sidechain_transcript_path=str(running.sidechain_transcript_path) if running.sidechain_transcript_path else None,
        )
        self._tasks[task_id] = bg

        async_task = asyncio.create_task(self._consume_running(task_id))
        self._async_tasks[task_id] = async_task

        def cancel() -> None:
            running.abort_event.set()
            if running.producer_task is not None and not running.producer_task.done():
                running.producer_task.cancel()
            async_task.cancel()

        bg.cancel = cancel
        return task_id

    async def _run_background(
        self, task_id: str, fork_conversation: Any = None
    ) -> None:
        bg = self._tasks.get(task_id)
        if bg is None:
            return

        try:
            prompt = bg.task if fork_conversation is None else ""
            async for event in bg.agent.run_turn_stream(prompt, max_steps=getattr(bg.agent, "team_max_turns", 50)):
                from bigcode.engine.events import TurnCompleted
                if isinstance(event, TurnCompleted):
                    bg.result = event.assistant_text
            bg.status = "completed"
        except asyncio.CancelledError:
            bg.status = "cancelled"
            bg.result = "Task was cancelled"
        except Exception as e:
            log.error("Background task %s failed: %s", task_id, e)
            bg.status = "failed"
            bg.result = f"Error: {e}"
        finally:
            bg.end_time = time.monotonic()
            bg.progress.input_tokens = getattr(bg.agent, "total_input_tokens", 0)
            bg.progress.output_tokens = getattr(bg.agent, "total_output_tokens", 0)
            self._async_tasks.pop(task_id, None)
            await self._notify_queue.put(task_id)

    def adopt_running(
        self,
        running: RunningSubagent,
        name: str = "",
        partial_result: str = "",
    ) -> str:
        return self.launch_running(running, name=name, partial_result=partial_result)

    async def _consume_running(self, task_id: str) -> None:
        bg = self._tasks.get(task_id)
        if bg is None or bg.running is None:
            return
        running = bg.running

        try:
            while True:
                item = await running.events.get()
                if item is RUNNING_SUBAGENT_DONE:
                    break
                self._apply_running_event(bg, item)
            if running.exception is not None:
                bg.status = "failed"
                bg.result = f"Error: {running.exception}"
            elif running.stop_reason == "cancelled":
                bg.status = "cancelled"
                bg.result = running.partial_text or bg.result or "Task was cancelled"
            else:
                bg.status = "completed"
                bg.result = running.partial_text or bg.result
        except asyncio.CancelledError:
            bg.status = "cancelled"
            bg.result = running.partial_text or bg.result or "Task was cancelled"
        except Exception as e:
            log.error("Background task %s failed: %s", task_id, e)
            bg.status = "failed"
            bg.result = f"Error: {e}"
        finally:
            bg.end_time = time.monotonic()
            bg.progress.input_tokens = getattr(bg.agent, "total_input_tokens", 0)
            bg.progress.output_tokens = getattr(bg.agent, "total_output_tokens", 0)
            bg.progress.tool_call_count = running.tool_use_count
            bg.stop_reason = running.stop_reason
            self._async_tasks.pop(task_id, None)
            await self._notify_queue.put(task_id)

    def _apply_running_event(self, bg: BackgroundTask, event: AgentEvent) -> None:
        from bigcode.engine.events import StatusEvent, StreamEvent, ToolCompleted, TurnCompleted

        bg.progress.last_activity = getattr(event, "event_type", "")
        if isinstance(event, StreamEvent):
            bg.result = bg.running.partial_text if bg.running else (bg.result + event.text)
        elif isinstance(event, ToolCompleted):
            bg.progress.tool_call_count = bg.running.tool_use_count if bg.running else bg.progress.tool_call_count + 1
            bg.progress.last_activity = event.tool_name
        elif isinstance(event, TurnCompleted):
            bg.result = event.assistant_text
            bg.stop_reason = event.stop_reason
        elif isinstance(event, StatusEvent):
            bg.progress.last_activity = event.status

    def get(self, task_id: str) -> BackgroundTask | None:
        return self._tasks.get(task_id)

    def list_tasks(self) -> list[BackgroundTask]:
        return list(self._tasks.values())

    def cancel(self, task_id: str) -> bool:
        bg = self._tasks.get(task_id)
        if bg is None or bg.status != "running":
            return False
        if bg.cancel is not None:
            bg.cancel()
            return True
        async_task = self._async_tasks.get(task_id)
        if async_task and not async_task.done():
            async_task.cancel()
            return True
        return False

    def poll_completed(self) -> list[BackgroundTask]:
        completed: list[BackgroundTask] = []
        while not self._notify_queue.empty():
            try:
                task_id = self._notify_queue.get_nowait()
                bg = self._tasks.get(task_id)
                if bg is not None:
                    completed.append(bg)
            except asyncio.QueueEmpty:
                break
        return completed

    async def cancel_all(self) -> None:
        tasks = list(self._async_tasks.items())
        for task_id, task in tasks:
            self.cancel(task_id)
            if not task.done():
                task.cancel()
        await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)
