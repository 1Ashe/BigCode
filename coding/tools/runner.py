from __future__ import annotations

import asyncio
import json
import shlex
import time
from pathlib import Path
from typing import Any, AsyncIterator

from pydantic import ValidationError

from bigcode.coding.hooks import HookContext, LifecycleEvent, ToolRejectedError

from .base import PermissionDecision, ToolExecutionContext, ToolRunResult
from .artifacts import serialized_chars
from .output_limits import limit_tool_run_result
from .permissions import decide_permission
from .registry import ToolRegistry


from bigcode.engine.loop import ToolUse
from .approval import _permission_approval_lines, _permission_summary


class ToolRunner:
    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    async def run_tool_uses(self, tool_uses: list[ToolUse], ctx: ToolExecutionContext) -> AsyncIterator[Any]:
        self._ensure_registry_context(ctx)
        safe_batch: list[tuple[int, ToolUse]] = []

        async def flush_safe_batch() -> AsyncIterator[Any]:
            nonlocal safe_batch
            if not safe_batch:
                return
            batch = safe_batch
            safe_batch = []
            queues: list[asyncio.Queue[Any]] = [asyncio.Queue() for _ in batch]

            async def pump(queue: asyncio.Queue[Any], tool_use: ToolUse) -> None:
                try:
                    async for event in self.run_one_stream(tool_use, ctx):
                        await queue.put(event)
                finally:
                    await queue.put(None)

            tasks = [asyncio.create_task(pump(queue, tool_use)) for queue, (_, tool_use) in zip(queues, batch)]
            active = set(range(len(queues)))
            ordered_results: list[tuple[int, ToolRunResult[Any]]] = []
            getters = {}
            try:
                while active:
                    getters = {asyncio.create_task(queues[i].get()): i for i in active}
                    done, pending = await asyncio.wait(getters, return_when=asyncio.FIRST_COMPLETED)
                    for pending_task in pending:
                        pending_task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    for done_task in done:
                        queue_index = getters[done_task]
                        event = done_task.result()
                        if event is None:
                            active.discard(queue_index)
                            continue
                        if isinstance(event, ToolRunResult):
                            ordered_results.append((batch[queue_index][0], event))
                            continue
                        yield event
                await asyncio.gather(*tasks)
                for _, result in sorted(ordered_results, key=lambda item: item[0]):
                    yield result
            finally:
                for task in [*getters, *tasks]:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*getters, *tasks, return_exceptions=True)

        for idx, tool_use in enumerate(tool_uses):
            if ctx.abort_event.is_set():
                async for event in flush_safe_batch():
                    yield event
                for event in self._aborted_result(tool_use, ctx):
                    yield event
                continue

            if self._is_concurrency_safe(tool_use, ctx):
                safe_batch.append((idx, tool_use))
                continue
            async for event in flush_safe_batch():
                yield event
            async for event in self.run_one_stream(tool_use, ctx):
                yield event
        async for event in flush_safe_batch():
            yield event

    async def run_one(self, tool_use: ToolUse, ctx: ToolExecutionContext) -> ToolRunResult[Any]:
        result: ToolRunResult[Any] | None = None
        async for event in self.run_one_stream(tool_use, ctx):
            if isinstance(event, ToolRunResult):
                result = event
        if result is None:
            return ToolRunResult(tool_use.id, tool_use.name, is_error=True, error_message="Tool execution did not produce a result.")
        return result

    async def run_one_stream(self, tool_use: ToolUse, ctx: ToolExecutionContext) -> AsyncIterator[Any]:
        self._ensure_registry_context(ctx)
        started = time.perf_counter()
        from bigcode.engine.events import ToolStarted

        yield ToolStarted(session_id=ctx.session_id, tool_use_id=tool_use.id, tool_name=tool_use.name)

        tool = self.registry.get(tool_use.name)
        if tool is None:
            run_result = self._unknown_tool_result(tool_use)
            for event in self._finish(tool_use, ctx, started, tool_use.name, run_result):
                yield event
            yield run_result
            return
        if self.registry.is_deferred(tool) and tool.name not in self.registry.discovered_tool_names():
            run_result = self._unknown_tool_result(
                tool_use,
                message=f"Unknown tool: {tool_use.name}. Load deferred tools with Tool_Search before calling them.",
            )
            for event in self._finish(tool_use, ctx, started, tool_use.name, run_result):
                yield event
            yield run_result
            return
        try:
            input_model = tool.input_model.model_validate(tool_use.input)
        except ValidationError as exc:
            run_result = ToolRunResult(tool_use.id, tool.name, is_error=True, error_message=f"Invalid input: {exc}")
            for event in self._finish(
                tool_use,
                ctx,
                started,
                tool.name,
                run_result,
            ):
                yield event
            yield run_result
            return
        if not tool.is_enabled(ctx):
            run_result = ToolRunResult(tool_use.id, tool.name, is_error=True, error_message=f"Tool {tool.name} is disabled.")
            for event in self._finish(
                tool_use,
                ctx,
                started,
                tool.name,
                run_result,
            ):
                yield event
            yield run_result
            return
        validation = await tool.validate_input(input_model, ctx)
        if not validation.ok:
            run_result = ToolRunResult(tool_use.id, tool.name, is_error=True, error_message=validation.message)
            for event in self._finish(
                tool_use,
                ctx,
                started,
                tool.name,
                run_result,
            ):
                yield event
            yield run_result
            return

        hook_ctx = _hook_context(LifecycleEvent.PRE_TOOL_USE.value, tool.name, input_model.model_dump())
        rejected = await self._run_pre_tool_hooks(hook_ctx, ctx)
        if rejected is not None:
            run_result = ToolRunResult(
                tool_use.id,
                tool.name,
                is_error=True,
                error_message=rejected.reason or f"Tool rejected by hook {rejected.hook_id}.",
                metadata={"hook_rejected": True, "hook_id": rejected.hook_id},
            )
            for event in self._finish(tool_use, ctx, started, tool.name, run_result):
                yield event
            yield run_result
            return

        perm = await decide_permission(tool, input_model, ctx)
        if perm.behavior == "deny":
            run_result = ToolRunResult(tool_use.id, tool.name, is_error=True, error_message=perm.message or "Permission denied.")
            for event in self._finish(
                tool_use,
                ctx,
                started,
                tool.name,
                run_result,
            ):
                yield event
            yield run_result
            return
        if perm.behavior == "ask":
            from bigcode.engine.events import PermissionRequested, PermissionResolved

            approval_lines = _permission_approval_lines(tool.name, input_model.model_dump(), ctx)
            summary = approval_lines[0] if len(approval_lines) == 1 else _permission_summary(tool.name, input_model.model_dump(), ctx)
            yield PermissionRequested(
                session_id=ctx.session_id,
                tool_use_id=tool_use.id,
                tool_name=tool.name,
                summary=summary,
                metadata={
                    "message": perm.message,
                    "reason": perm.reason,
                    "decision_reason": perm.decision_reason,
                    "approval_lines": approval_lines,
                },
            )
            approved, source = await self._ask_permission(tool, input_model, perm, ctx, approval_lines=approval_lines)
            yield PermissionResolved(
                session_id=ctx.session_id,
                tool_use_id=tool_use.id,
                tool_name=tool.name,
                approved=approved,
                source=source,
            )
            if not approved:
                run_result = ToolRunResult(tool_use.id, tool.name, is_error=True, error_message="permission denied by user.")
                for event in self._finish(
                    tool_use,
                    ctx,
                    started,
                    tool.name,
                    run_result,
                ):
                    yield event
                yield run_result
                return

        try:
            def on_progress(progress: Any) -> None:
                from bigcode.engine.events import ToolProgress

                progress_events.append(
                    ToolProgress(
                        session_id=ctx.session_id,
                        tool_use_id=tool_use.id,
                        tool_name=tool.name,
                        progress=progress,
                    )
                )

            progress_events: list[Any] = []
            result = await tool.call(input_model, ctx, on_progress=on_progress)
            for progress_event in progress_events:
                yield progress_event
            run_result = ToolRunResult(tool_use.id, tool.name, output=result)
        except Exception as exc:
            run_result = ToolRunResult(tool_use.id, tool.name, is_error=True, error_message=str(exc))

        self._offload_large_result(run_result, tool.max_result_chars, ctx)
        run_result = limit_tool_run_result(run_result, tool.max_result_chars)
        self._record_metadata_carryover(tool.name, input_model.model_dump(), run_result, ctx)
        await self._run_post_tool_hooks(tool.name, input_model.model_dump(), run_result, ctx)
        for event in self._finish(tool_use, ctx, started, tool.name, run_result):
            yield event
        yield run_result

    def _aborted_result(self, tool_use: ToolUse, ctx: ToolExecutionContext) -> list[Any]:
        started = time.perf_counter()
        from bigcode.engine.events import ToolStarted

        return [
            ToolStarted(session_id=ctx.session_id, tool_use_id=tool_use.id, tool_name=tool_use.name),
            *self._finish(
                tool_use,
                ctx,
                started,
                tool_use.name,
                ToolRunResult(tool_use.id, tool_use.name, is_error=True, error_message="Aborted."),
            ),
            ToolRunResult(tool_use.id, tool_use.name, is_error=True, error_message="Aborted."),
        ]

    def _unknown_tool_result(self, tool_use: ToolUse, *, message: str | None = None) -> ToolRunResult[Any]:
        return ToolRunResult(
            tool_use.id,
            tool_use.name,
            is_error=True,
            error_message=message or f"Unknown tool: {tool_use.name}",
            metadata={"unknown_tool": True},
        )

    async def _run_pre_tool_hooks(self, hook_ctx: HookContext, ctx: ToolExecutionContext) -> ToolRejectedError | None:
        if ctx.hook_engine is None:
            return None
        return await ctx.hook_engine.run_pre_tool_hooks(hook_ctx)

    async def _run_post_tool_hooks(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        run_result: ToolRunResult[Any],
        ctx: ToolExecutionContext,
    ) -> None:
        if ctx.hook_engine is None:
            return
        hook_ctx = _hook_context(LifecycleEvent.POST_TOOL_USE.value, tool_name, tool_args)
        hook_ctx.message = _tool_result_message(run_result)
        hook_ctx.error = run_result.error_message if run_result.is_error else ""
        try:
            await ctx.hook_engine.run_hooks(LifecycleEvent.POST_TOOL_USE.value, hook_ctx)
        except Exception:
            return

    def _finish(
        self,
        tool_use: ToolUse,
        ctx: ToolExecutionContext,
        started: float,
        tool_name: str,
        result: ToolRunResult[Any],
    ) -> list[Any]:
        duration_ms = int((time.perf_counter() - started) * 1000)
        from bigcode.engine.events import ErrorEvent, ToolCompleted

        events: list[Any] = [
            ToolCompleted(
                session_id=ctx.session_id,
                tool_use_id=tool_use.id,
                tool_name=tool_name,
                is_error=result.is_error,
                duration_ms=duration_ms,
                metadata={
                    "truncated": bool(result.metadata.get("truncated") or (result.output and result.output.metadata.get("truncated"))),
                    "status": result.metadata.get("status") or (result.output.metadata.get("status") if result.output else None),
                },
            )
        ]
        if result.is_error:
            events.append(
                ErrorEvent(
                    session_id=ctx.session_id,
                    tool_use_id=tool_use.id,
                    tool_name=tool_name,
                    message=result.error_message or "Tool execution failed.",
                )
            )
        return events

    async def _ask_permission(
        self,
        tool: Any,
        input_model: Any,
        decision: PermissionDecision,
        ctx: ToolExecutionContext,
        *,
        approval_lines: list[str] | None = None,
    ) -> tuple[bool, str]:
        if ctx.permission_context.mode == "dontAsk" or ctx.permission_context.should_avoid_permission_prompts:
            return False, "mode"
        if ctx.is_non_interactive_session:
            return False, "non_interactive"
        lines = approval_lines or _permission_approval_lines(tool.name, input_model.model_dump(), ctx)
        for line in lines:
            approved = await _approve_line(line, ctx)
            if not approved:
                return False, "user"
        return True, "user"

    def _is_concurrency_safe(self, tool_use: ToolUse, ctx: ToolExecutionContext) -> bool:
        tool = self.registry.get(tool_use.name)
        if tool is None:
            return False
        try:
            input_model = tool.input_model.model_validate(tool_use.input)
        except ValidationError:
            return False
        return tool.is_concurrency_safe(input_model, ctx)

    def _ensure_registry_context(self, ctx: ToolExecutionContext) -> None:
        if ctx.tool_registry is None:
            ctx.tool_registry = self.registry

    def _offload_large_result(self, result: ToolRunResult[Any], max_chars: int, ctx: ToolExecutionContext) -> None:
        if result.output is None or ctx.artifact_store is None:
            return
        original_chars = serialized_chars(result.output.data)
        if original_chars <= max_chars:
            return

        record = ctx.artifact_store.write_tool_output(
            tool_use_id=result.tool_use_id,
            tool_name=result.tool_name,
            output=result.output.data,
            output_metadata=result.output.metadata,
            run_metadata=result.metadata,
            is_error=result.is_error,
            error_message=result.error_message,
        )
        metadata = {
            "artifact_path": record.artifact_path,
            "original_chars": record.original_chars,
        }

        result.metadata = {**result.metadata, **metadata}
        result.output.metadata = {**result.output.metadata, **metadata}
        if result.tool_name == "Read" and isinstance(result.output.data, dict):
            file_path = result.output.data.get("file_path")
            if isinstance(file_path, str):
                ctx.read_file_state.mark_partial_view(Path(file_path))

    def _record_metadata_carryover(self, tool_name: str, tool_input: dict[str, Any], result: ToolRunResult[Any], ctx: ToolExecutionContext) -> None:
        if tool_name == "SkillLoad" and not result.is_error:
            name = tool_input.get("name")
            if isinstance(name, str) and ctx.services.record_loaded_skill is not None:
                ctx.services.record_loaded_skill(name)
        if tool_name == "Bash" and ctx.services.record_last_verification is not None:
            command = tool_input.get("command")
            if isinstance(command, str) and _is_verification_command(command):
                exit_code = None
                if result.output and isinstance(result.output.data, dict):
                    value = result.output.data.get("exit_code")
                    exit_code = value if isinstance(value, int) else None
                ctx.services.record_last_verification(command=command, exit_code=exit_code)


def _hook_context(event: str, tool_name: str, tool_args: dict[str, Any]) -> HookContext:
    file_path = tool_args.get("file_path") or tool_args.get("path") or ""
    return HookContext(
        event_name=event,
        tool_name=tool_name,
        tool_args=tool_args,
        file_path=str(file_path) if file_path is not None else "",
    )


def _tool_result_message(run_result: ToolRunResult[Any]) -> str:
    if run_result.is_error:
        return run_result.error_message
    if run_result.output is None:
        return ""
    try:
        return json.dumps(run_result.output.data, ensure_ascii=False, sort_keys=True)
    except TypeError:
        return str(run_result.output.data)


async def _approve_line(line: str, ctx: ToolExecutionContext) -> bool:
    if ctx.approval_cache is not None and line in ctx.approval_cache:
        return ctx.approval_cache[line]
    if ctx.approval_callback is not None:
        approved = await ctx.approval_callback(line)
    else:
        return False
    if ctx.approval_cache is not None and approved:
        ctx.approval_cache[line] = approved
    return approved


def _is_verification_command(command: str) -> bool:
    lowered = command.strip().lower()
    if not lowered:
        return False
    try:
        parts = shlex.split(lowered)
    except ValueError:
        parts = lowered.split()
    if not parts:
        return False
    joined = " ".join(parts)
    first = parts[0]
    if first in {"pytest", "mypy", "ruff"}:
        return True
    if first in {"cargo", "npm", "pnpm", "yarn"} and any(part in {"test", "build", "lint"} for part in parts[1:]):
        return True
    if first in {"python", "python3"}:
        return any(part in {"pytest", "unittest", "mypy"} or part.endswith("pytest") for part in parts[1:])
    if joined.startswith(("test", "lint", "build", "unittest")):
        return True
    return any(keyword in joined for keyword in (" pytest", " unittest", " lint", " mypy", " ruff", " test", " build"))
