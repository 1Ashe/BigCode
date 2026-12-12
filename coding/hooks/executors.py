from __future__ import annotations

import logging

from bigcode.coding.ports import HttpOperations, ProcessRunner, ProcessTimeoutError

from .models import Action, ActionResult, HookContext

log = logging.getLogger(__name__)


async def execute_command(action: Action, ctx: HookContext, runner: ProcessRunner) -> ActionResult:
    command = ctx.expand(action.command)
    try:
        result = await runner.run(command, timeout=action.timeout, merge_stderr=True)
        output = result.stdout.decode(errors="replace").strip() if result.stdout else ""
        return ActionResult(output=output, success=result.returncode == 0)
    except ProcessTimeoutError:
        return ActionResult(output=f"Command timed out after {action.timeout}s: {command}", success=False)
    except Exception as exc:
        return ActionResult(output=f"Command execution error: {exc}", success=False)


async def execute_prompt(action: Action, ctx: HookContext) -> ActionResult:
    return ActionResult(output=ctx.expand(action.message), success=True)


async def execute_http(action: Action, ctx: HookContext, http: HttpOperations) -> ActionResult:
    url = ctx.expand(action.url)
    body = ctx.expand(action.body) if action.body else None
    method = action.method or "POST"
    headers = {key: ctx.expand(str(value)) for key, value in action.headers.items()}
    if body and "Content-Type" not in headers:
        headers["Content-Type"] = "application/json"
    try:
        status, response_body = await http.request(method, url, headers=headers, body=body, timeout=action.timeout)
        return ActionResult(output=f"HTTP {status}: {response_body}", success=200 <= status < 300)
    except Exception as exc:
        return ActionResult(output=f"HTTP error: {exc}", success=False)


async def execute_agent(action: Action, ctx: HookContext) -> ActionResult:
    prompt = ctx.expand(action.prompt)
    log.info("Agent hook executor stub called with prompt: %s", prompt[:100])
    return ActionResult(output="agent executor not yet implemented", success=True)


async def execute_action(action: Action, ctx: HookContext, runner: ProcessRunner, http: HttpOperations) -> ActionResult:
    if action.type == "command":
        return await execute_command(action, ctx, runner)
    if action.type == "http":
        return await execute_http(action, ctx, http)
    if action.type == "prompt":
        return await execute_prompt(action, ctx)
    if action.type == "agent":
        return await execute_agent(action, ctx)
    return ActionResult(output=f"Unknown action type: {action.type}", success=False)
