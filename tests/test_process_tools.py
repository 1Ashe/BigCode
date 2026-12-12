"""Bash and hook actions through their process and HTTP interfaces.

The fakes record what the tools ask for; one test runs the real local runner to show the wiring.
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import URLError

from bigcode.coding.hooks.engine import HookEngine
from bigcode.coding.hooks.events import LifecycleEvent
from bigcode.coding.hooks.models import Action, Hook, HookContext, ToolRejectedError
from bigcode.coding.ports import CommandResult, ProcessTimeoutError
from bigcode.coding.tools import ToolExecutionContext, ToolRegistry, ToolRunner, ToolUse
from bigcode.coding.tools.bash.Bash import BashTool
from bigcode.coding.tools.permissions import ToolPermissionContext
from bigcode.coding.tools.read_file_state import ReadFileState
from bigcode.connections.process.local import LocalProcessRunner

ANNOTATION = "[This command failed due to a filesystem write restriction enforced by the OS-level"


class FakeRunner:
    def __init__(self, result: CommandResult | None = None, error: Exception | None = None) -> None:
        self.result, self.error, self.calls = result, error, []

    async def run(self, command, *, timeout, cwd=None, sandbox_config=None, dangerously_disable_sandbox=False, merge_stderr=False):
        self.calls.append({
            "command": command, "timeout": timeout, "cwd": cwd, "sandbox_config": sandbox_config,
            "dangerously_disable_sandbox": dangerously_disable_sandbox, "merge_stderr": merge_stderr,
        })
        if self.error is not None:
            raise self.error
        return self.result


class FakeHttp:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response, self.error, self.calls = response, error, []

    async def request(self, method, url, *, headers, body=None, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body, "timeout": timeout})
        if self.error is not None:
            raise self.error
        return self.response


class BashToolTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name).resolve()
        self.runner = FakeRunner()
        self.ctx = ToolExecutionContext(
            cwd=self.cwd, workspace_roots=[self.cwd], permission_context=ToolPermissionContext(mode="auto"),
            read_file_state=ReadFileState(), abort_event=threading.Event(), session_id="session", process=self.runner,
        )
        registry = ToolRegistry()
        registry.register(BashTool())
        self.registry = registry

    def run_bash(self, **data):
        return asyncio.run(ToolRunner(self.registry).run_one(ToolUse("call", "Bash", data), self.ctx))

    def test_the_command_runs_in_the_workspace_and_results_are_shaped(self) -> None:
        self.runner.result = CommandResult(stdout=b"out", stderr=b"err", returncode=3)

        result = self.run_bash(command="make test", timeout=5, dangerously_disable_sandbox=True)

        self.assertFalse(result.is_error, result.error_message)
        self.assertEqual(result.output.data, {"command": "make test", "exit_code": 3, "stdout": "out", "stderr": "err"})
        self.assertEqual(self.runner.calls, [{
            "command": "make test", "timeout": 5, "cwd": self.cwd, "sandbox_config": None,
            "dangerously_disable_sandbox": True, "merge_stderr": False,
        }])

    def test_a_timeout_is_reported_as_a_tool_error(self) -> None:
        self.runner.error = ProcessTimeoutError("Command timed out after 5s")

        result = self.run_bash(command="sleep 100", timeout=5)

        self.assertTrue(result.is_error)
        self.assertEqual(result.error_message, "Command timed out after 5s")

    def test_output_is_cut_to_the_last_hundred_thousand_characters(self) -> None:
        self.runner.result = CommandResult(stdout=b"x" * 100_010 + b"tail", stderr=b"", returncode=0)

        data = self.run_bash(command="yes").output.data

        self.assertEqual((len(data["stdout"]), data["stdout"][-4:]), (100_000, "tail"))

    def test_sandbox_failures_are_explained_only_when_the_command_ran_sandboxed(self) -> None:
        denied = b"bash: /etc/passwd: Permission denied\n"
        self.runner.result = CommandResult(stdout=b"", stderr=denied, returncode=1, sandboxed=True)
        sandboxed = self.run_bash(command="touch /etc/passwd").output.data["stderr"]
        self.runner.result = CommandResult(stdout=b"", stderr=denied, returncode=1, sandboxed=False)
        plain = self.run_bash(command="touch /etc/passwd").output.data["stderr"]

        self.assertTrue(sandboxed.startswith(denied.decode().rstrip()))
        self.assertIn(ANNOTATION, sandboxed)
        self.assertEqual(plain, denied.decode())
        self.assertNotIn(ANNOTATION, plain)

    def test_a_real_command_runs_through_the_local_runner(self) -> None:
        async def scenario():
            runner = LocalProcessRunner()
            plain = await runner.run("echo hello", timeout=20, cwd=self.cwd)
            status = await runner.run("exit 3", timeout=20, cwd=self.cwd)
            merged = await runner.run("echo problem 1>&2", timeout=20, merge_stderr=True)
            return plain, status, merged

        plain, status, merged = asyncio.run(scenario())

        self.assertEqual((plain.returncode, plain.stdout.strip(), plain.sandboxed), (0, b"hello", False))
        self.assertEqual(status.returncode, 3)
        self.assertEqual((merged.returncode, merged.stdout.strip()), (0, b"problem"))
        # With the streams merged there is no separate stderr to report.
        self.assertIsNone(merged.stderr)

    def test_a_command_exceeding_its_timeout_is_killed_and_reported(self) -> None:
        # A shell command that waits, so the test does not depend on what PATH provides.
        waiting = "ping -n 6 127.0.0.1 > nul" if sys.platform == "win32" else "sleep 6"

        async def scenario():
            try:
                await LocalProcessRunner().run(waiting, timeout=1, cwd=self.cwd)
            except ProcessTimeoutError as exc:
                return str(exc)
            return None

        # The command outlives its timeout by five seconds. Stopping only the shell would leave it
        # running with the pipes open, and the loop could not close before it ended.
        started = time.monotonic()
        self.assertEqual(asyncio.run(scenario()), "Command timed out after 1s")
        self.assertLess(time.monotonic() - started, 4)


class HookActionTests(unittest.IsolatedAsyncioTestCase):
    def engine(self, *hooks, hook=None, runner=None, http=None):
        """Hooks positionally or as ``hook``; the fakes by keyword, so one cannot be mistaken for the other."""
        return HookEngine([*hooks, *([hook] if hook else [])], runner=runner or FakeRunner(), http=http or FakeHttp())

    async def test_a_command_hook_reports_its_output_and_exit_status(self) -> None:
        runner = FakeRunner(CommandResult(stdout=b"  built fine  \n", stderr=b"warning", returncode=0, sandboxed=True))
        engine = self.engine(hook=Hook("build", LifecycleEvent.SESSION_START.value, Action("command", command="make build")), runner=runner)

        await engine.run_hooks(LifecycleEvent.SESSION_START.value, HookContext())

        notes = engine.drain_notifications()
        self.assertEqual([(note.hook_id, note.event, note.output, note.success) for note in notes], [("build", "session_start", "built fine", True)])
        self.assertEqual((runner.calls[0]["command"], runner.calls[0]["timeout"], runner.calls[0]["merge_stderr"]), ("make build", 30, True))
        self.assertEqual(runner.calls[0]["cwd"], None)

    async def test_a_failing_command_hook_is_an_unsuccessful_result_not_an_error(self) -> None:
        failed = self.engine(hook=Hook("h", "turn_end", Action("command", command="false")), runner=FakeRunner(CommandResult(stdout=b"", stderr=b"boom", returncode=2)))
        timed_out = self.engine(hook=Hook("h", "turn_end", Action("command", command="sleep 90")), runner=FakeRunner(error=ProcessTimeoutError("Command timed out after 30s")))
        missing = self.engine(hook=Hook("h", "turn_end", Action("command", command="make")), runner=FakeRunner(error=OSError("no shell")))

        for engine in (failed, timed_out, missing):
            await engine.run_hooks("turn_end", HookContext())

        self.assertEqual([(note.success, note.output) for note in failed.drain_notifications()], [(False, "")])
        self.assertEqual([(note.success, note.output) for note in timed_out.drain_notifications()], [(False, "Command timed out after 30s: sleep 90")])
        self.assertEqual([(note.success, note.output) for note in missing.drain_notifications()], [(False, "Command execution error: no shell")])

    async def test_an_http_hook_posts_the_expanded_body_and_reports_the_status(self) -> None:
        http = FakeHttp(response=(201, '{"ok": true}'))
        action = Action("http", url="https://example.invalid/$EVENT", method="", body="changed $TOOL_NAME", timeout=7)
        engine = self.engine(hook=Hook("notify", LifecycleEvent.POST_TOOL_USE.value, action), http=http)

        await engine.run_hooks(LifecycleEvent.POST_TOOL_USE.value, HookContext(tool_name="Write"))

        self.assertEqual(http.calls, [{
            "method": "POST", "url": "https://example.invalid/post_tool_use",
            "headers": {"Content-Type": "application/json"}, "body": "changed Write", "timeout": 7,
        }])
        self.assertEqual([(note.output, note.success) for note in engine.drain_notifications()], [('HTTP 201: {"ok": true}', True)])

    async def test_an_unreachable_http_hook_is_an_unsuccessful_result(self) -> None:
        engine = self.engine(hook=Hook("notify", "turn_end", Action("http", url="https://example.invalid")), http=FakeHttp(error=URLError("name resolution failed")))

        await engine.run_hooks("turn_end", HookContext())

        self.assertEqual([(note.output, note.success) for note in engine.drain_notifications()], [("HTTP error: <urlopen error name resolution failed>", False)])

    async def test_a_prompt_hook_supplies_text_for_the_next_request(self) -> None:
        engine = self.engine(hook=Hook("remind", LifecycleEvent.PRE_SEND.value, Action("prompt", message="Remember $EVENT")))

        await engine.run_hooks(LifecycleEvent.PRE_SEND.value, HookContext())
        notes = engine.drain_notifications()

        self.assertEqual(engine.get_prompt_messages(), ["Remember pre_send"])
        self.assertEqual(engine.get_prompt_messages(), [])
        self.assertEqual([(note.output, note.success) for note in notes], [("Remember pre_send", True)])

    async def test_a_pre_tool_hook_can_reject_the_tool_call(self) -> None:
        blocking = Hook("guard", LifecycleEvent.PRE_TOOL_USE.value, Action("command", command="echo blocked"), reject=True)
        passing = Hook("log", LifecycleEvent.PRE_TOOL_USE.value, Action("command", command="echo seen"))
        engine = self.engine(blocking, passing, runner=FakeRunner(CommandResult(stdout=b"blocked\n", stderr=b"", returncode=0)))
        ctx = HookContext(tool_name="Bash")

        rejection = await engine.run_pre_tool_hooks(ctx)

        self.assertIsInstance(rejection, ToolRejectedError)
        self.assertEqual((rejection.tool, rejection.reason, rejection.hook_id), ("Bash", "blocked", "guard"))
        self.assertFalse(passing.executed)
        self.assertEqual([(note.hook_id, note.output) for note in engine.drain_notifications()], [("guard", "blocked")])

    async def test_run_once_hooks_are_skipped_the_second_time(self) -> None:
        runner = FakeRunner(CommandResult(stdout=b"once", stderr=b"", returncode=0))
        engine = self.engine(hook=Hook("once", "turn_start", Action("command", command="echo once"), once=True), runner=runner)

        await engine.run_hooks("turn_start", HookContext())
        await engine.run_hooks("turn_start", HookContext())

        self.assertEqual(len(runner.calls), 1)

    async def test_an_async_hook_is_awaited_when_the_engine_closes(self) -> None:
        class SlowRunner(FakeRunner):
            async def run(self, *args, **kwargs):
                await asyncio.sleep(0.05)
                return await super().run(*args, **kwargs)

        engine = self.engine(hook=Hook("late", "turn_end", Action("command", command="echo later"), async_exec=True), runner=SlowRunner(CommandResult(stdout=b"later", stderr=b"", returncode=0)))

        await engine.run_hooks("turn_end", HookContext())
        self.assertEqual(engine.drain_notifications(), [])
        await engine.close()

        self.assertEqual([(note.hook_id, note.output) for note in engine.drain_notifications()], [("late", "later")])


if __name__ == "__main__":
    unittest.main()
