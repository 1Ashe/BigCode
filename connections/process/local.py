"""Shell commands on the host, isolated with bubblewrap when the session asks for it."""
from __future__ import annotations

import asyncio
import os
import signal
import sys
import tempfile
from pathlib import Path
from typing import Any

from bigcode.coding.ports import CommandResult, ProcessRunner, ProcessTimeoutError
from bigcode.connections.process.sandbox import BubblewrapBuilder, scrub_after_command, should_use_sandbox

# On POSIX every command gets its own process group, so a timeout can stop what the shell started.
_PROCESS_GROUP = {} if sys.platform == "win32" else {"start_new_session": True}


class LocalProcessRunner:
    async def run(
        self,
        command: str,
        *,
        timeout: float,
        cwd: Path | None = None,
        sandbox_config: Any | None = None,
        dangerously_disable_sandbox: bool = False,
        merge_stderr: bool = False,
    ) -> CommandResult:
        sandboxed = should_use_sandbox(
            command=command,
            dangerously_disable_sandbox=dangerously_disable_sandbox,
            config=sandbox_config,
        )
        if sandboxed and sandbox_config:
            tmp_dir = tempfile.mkdtemp(prefix="bigcode-sandbox-")
            cmd_args = BubblewrapBuilder(sandbox_config).build(
                command,
                shell_path="/bin/bash",
                chdir=str(cwd),
                tmp_dir=tmp_dir,
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **_PROCESS_GROUP,
            )
        else:
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=cwd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT if merge_stderr else asyncio.subprocess.PIPE,
                **_PROCESS_GROUP,
            )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.CancelledError:
            await _stop_tree(proc)
            raise
        except asyncio.TimeoutError:
            await _stop_tree(proc)
            raise ProcessTimeoutError(f"Command timed out after {timeout}s") from None

        if sandboxed and sandbox_config and sandbox_config.scrub_paths:
            scrub_after_command(sandbox_config.scrub_paths)
        return CommandResult(stdout=stdout, stderr=stderr, returncode=proc.returncode, sandboxed=sandboxed)


async def _stop_tree(proc: asyncio.subprocess.Process) -> None:
    """Stop the command together with everything it started.

    Ending only the shell leaves its children running with the output pipes still open, so the
    caller cannot finish the turn, or exit, until those children end on their own.
    """
    if proc.returncode is None:
        if sys.platform == "win32":
            try:
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/PID", str(proc.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await killer.wait()
            except OSError:
                proc.kill()
            if proc.returncode is None:
                proc.kill()
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
    await proc.wait()
