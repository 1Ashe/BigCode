from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from bigcode.coding import StatusEvent, StreamEvent, serialize_agent_event
from bigcode.cli import main
from bigcode.modes.repl import BigCodeRepl
from bigcode.modes.run import run_once
from bigcode.coding.plan import PlanModeState
from bigcode.connections.storage.plan import PlanStore
from bigcode.coding.teams.mailbox import create_message
from bigcode.coding.teams.manager import TeamManager
from bigcode.connections.process.backend_detect import detect_backend
from bigcode.connections.storage.teams import TeamFileStore
from bigcode.coding.teams.models import AgentTeam, TeammateInfo
from bigcode.coding.tools.base import ToolExecutionContext
from bigcode.coding.tools.permissions import ToolPermissionContext
from bigcode.coding.tools.plan.AskUserQuestion import AskUserQuestionInput, AskUserQuestionTool
from bigcode.coding.tools.plan.ExitPlanMode import ExitPlanModeInput, ExitPlanModeTool
from bigcode.coding.tools.read_file_state import ReadFileState
from bigcode.ui.interaction import approve_plan, approve_tool, ask_questions


QUESTIONS = [
    {"question": "Pick one", "kind": "single", "options": [{"label": "A"}, {"label": "B"}]},
    {"question": "Pick many", "kind": "multiple", "options": [{"label": "C"}, {"label": "D"}]},
]


class ModeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, BIGCODE_HOME=str(self.home), BIGCODE_TEAM_PROMPT_FILE=""))

    def context(self):
        return ToolExecutionContext(
            cwd=self.home, workspace_roots=[self.home], permission_context=ToolPermissionContext(),
            read_file_state=ReadFileState(), abort_event=threading.Event(), session_id="s",
            plan_store=PlanStore(self.home), plan_state=PlanModeState(),
        )

    async def test_teammate_wakes_for_mail_then_shuts_down(self):
        manager = TeamManager(self.home, files=TeamFileStore(), detect_backend=detect_backend)
        team = manager.create_team("test", "lead")
        team.add_member(TeammateInfo("worker", "agent", "general", "model", "", "in-process", True))
        manager.save_team(team)
        mailbox = manager.get_mailbox(team.name)
        prompts = []

        async def turn(prompt):
            prompts.append(prompt)
            self.assertTrue(TeamFileStore().load_team(team.config_path).get_member("agent").is_active)
            mail_type = "text" if len(prompts) == 1 else "shutdown_request"
            mailbox.write("agent", create_message("lead", "agent", "next", "task", mail_type))
            yield StatusEvent("agent", "idle")

        session = SimpleNamespace(
            team_role="teammate", team_name=team.name, teammate_name="worker", session_id="agent",
            team_manager=manager, start=AsyncMock(), shutdown=AsyncMock(), run_turn_stream=turn,
        )
        with patch("asyncio.sleep", new_callable=AsyncMock):
            await asyncio.wait_for(run_once(session, "first"), timeout=2)
        self.assertEqual(prompts, [
            "first",
            'next\n\n<team-mailbox team="test" teammate="worker">\n'
            'from=lead type=text summary="task": next\n</team-mailbox>',
        ])
        self.assertFalse(TeamFileStore().load_team(team.config_path).get_member("agent").is_active)
        session.shutdown.assert_awaited_once()

    async def test_team_close_joins_workers_but_not_its_caller(self):
        manager = TeamManager(self.home, files=TeamFileStore(), detect_backend=detect_backend)
        ready = asyncio.Event()
        cleaned = asyncio.Event()

        async def worker():
            try:
                ready.set()
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0)
                cleaned.set()

        task = asyncio.create_task(worker())
        await ready.wait()
        manager.register_inprocess_handle("worker", SimpleNamespace(task=task))
        manager.register_inprocess_handle("self", SimpleNamespace(task=asyncio.current_task()))
        await manager.close()
        self.assertTrue(cleaned.is_set())
        self.assertTrue(task.cancelled())
        self.assertFalse(manager._inprocess_handles)
        await manager.close()

    async def test_plain_run_closes_renderer_and_session_on_error(self):
        event = StreamEvent("s", "hello")

        async def turn(prompt):
            yield event
            raise RuntimeError("turn failed")

        session = SimpleNamespace(team_role=None, start=AsyncMock(), shutdown=AsyncMock(), run_turn_stream=turn)
        with patch("bigcode.modes.run.BigCodeStreamRenderer") as renderer:
            with self.assertRaisesRegex(RuntimeError, "turn failed"):
                await run_once(session, "plain")
        renderer.return_value.handle.assert_called_once_with(event)
        renderer.return_value.close.assert_called_once()
        session.start.assert_awaited_once()
        session.shutdown.assert_awaited_once()

    async def test_jsonl_keeps_interactions_off_stdout(self):
        event = StreamEvent("s", "\u4f60\u597d")

        async def turn(prompt):
            self.assertTrue(await approve_tool("Write?"))
            self.assertEqual(await approve_plan("plan", "file"), {"approved": False, "feedback": "revise"})
            answers = await ask_questions(QUESTIONS)
            self.assertEqual(answers[0]["answer"], "A")
            self.assertEqual(answers[1]["answers"], ["D", "extra"])
            yield event

        session = SimpleNamespace(team_role="teammate", start=AsyncMock(), shutdown=AsyncMock(), run_turn_stream=turn)
        stdin = io.StringIO("invalid\ny\nn\nrevise\n\n2,3\nextra\ny\n")
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.multiple(sys, stdin=stdin, stdout=stdout, stderr=stderr):
            await run_once(session, "json", event_stream="jsonl")
            self.assertEqual(stdout.getvalue(), json.dumps(serialize_agent_event(event), ensure_ascii=False, sort_keys=True) + "\n")
            self.assertTrue(await approve_tool("Back?"))
        self.assertTrue(stdout.getvalue().endswith("Back? [y/N] "))
        for prompt in ("Write? [y/N] ", "Please type yes/y", "Plan file: file", "Feedback", "Question 1", "Other: "):
            self.assertIn(prompt, stderr.getvalue())
        session.shutdown.assert_awaited_once()

    async def test_tools_defer_without_callbacks_or_when_non_interactive(self):
        ctx = self.context()
        ctx.plan_state.active = True
        ctx.plan_store.write(ctx.session_id, "draft")
        request = AskUserQuestionInput(questions=QUESTIONS)
        with patch("builtins.input", side_effect=AssertionError("unexpected terminal read")):
            for non_interactive in (False, True):
                if non_interactive:
                    ctx.is_non_interactive_session = True
                    ctx.question_callback = ctx.plan_approval_callback = AsyncMock(side_effect=AssertionError)
                question = await AskUserQuestionTool().call(request, ctx)
                self.assertEqual(question.data, {"requires_answer": True, **request.model_dump()})
                plan = await ExitPlanModeTool().call(ExitPlanModeInput(), ctx)
                self.assertTrue(plan.data["requires_approval"])
                self.assertEqual(plan.data["plan"], "draft")
                self.assertTrue(ctx.plan_state.active)
                self.assertFalse(ctx.force_turn_end)

    async def test_tools_use_structured_callbacks(self):
        ctx = self.context()
        request = AskUserQuestionInput(questions=QUESTIONS)
        ctx.question_callback = AsyncMock(return_value=[{"answer": "A"}])
        result = await AskUserQuestionTool().call(request, ctx)
        ctx.question_callback.assert_awaited_once_with(request.model_dump()["questions"])
        self.assertEqual(result.data, {"answers": [{"answer": "A"}]})
        ctx.plan_state.active = True
        ctx.plan_state.pre_plan_permission_mode = "acceptEdits"
        path = ctx.plan_store.write(ctx.session_id, "draft")
        ctx.plan_approval_callback = AsyncMock(return_value={"approved": False, "feedback": "revise"})
        result = await ExitPlanModeTool().call(ExitPlanModeInput(), ctx)
        ctx.plan_approval_callback.assert_awaited_once_with("draft", str(path))
        self.assertEqual(result.data["feedback"], "revise")
        self.assertTrue(ctx.force_turn_end)
        ctx.plan_approval_callback = AsyncMock(return_value={"approved": True})
        await ExitPlanModeTool().call(ExitPlanModeInput(), ctx)
        self.assertFalse(ctx.plan_state.active)
        self.assertEqual(ctx.permission_context.mode, "acceptEdits")

    async def test_repl_routes_every_prompt_through_terminal_interaction(self):
        responses = []

        async def turn(prompt):
            responses.append(await session.approval_callback("Write?"))
            responses.append(await session.plan_approval_callback("draft", "file"))
            responses.extend(await session.question_callback(QUESTIONS[:1]))
            yield StatusEvent("s", "idle")

        session = SimpleNamespace(
            session_id="s", model_ref="model", config=SimpleNamespace(config_errors=[]),
            abort_event=threading.Event(), start=AsyncMock(), shutdown=AsyncMock(), run_turn_stream=turn,
            approval_callback=approve_tool, plan_approval_callback=approve_plan, question_callback=ask_questions,
        )
        repl = BigCodeRepl(session, ui=Mock())
        stdin = io.StringIO("hello\ny\nn\nrevise\n2\n/q\n")
        with patch.multiple(sys, stdin=stdin, stdout=io.StringIO()):
            with patch.object(repl, "run_terminal_interaction", wraps=repl.run_terminal_interaction) as interaction:
                await repl.run()
        self.assertEqual(interaction.await_count, 3)
        self.assertEqual(responses, [True, {"approved": False, "feedback": "revise"},
                                     {"question": "Pick one", "kind": "single", "answer": "B"}])
        self.assertIs(session.approval_callback, approve_tool)
        self.assertIs(session.plan_approval_callback, approve_plan)
        self.assertIs(session.question_callback, ask_questions)
        session.shutdown.assert_awaited_once()

    async def test_slash_aliases_apply_changes_and_keep_messages(self):
        ctx = self.context()
        session = SimpleNamespace(
            permission_context=ctx.permission_context, _save_snapshot=Mock(), plan_state=ctx.plan_state,
            plan_store=ctx.plan_store, session_id=ctx.session_id, make_tool_context=lambda: ctx,
            effective_cwd=self.home, set_effective_cwd=Mock(), worktree_manager=Mock(),
        )
        ui = Mock()
        repl = BigCodeRepl(session, ui=ui)
        repl.run_turn = AsyncMock()
        await repl.handle_command("/perm auto")
        ui.print.assert_called_with("permission mode: default -> auto")
        session._save_snapshot.assert_called_once()
        await repl.handle_command("/p inspect")
        repl.run_turn.assert_awaited_once_with("inspect", allow_escape_cancel=True)
        self.assertEqual(ctx.plan_state.pre_plan_permission_mode, "auto")
        self.assertEqual(ctx.permission_context.mode, "plan")
        await repl.handle_command("/plan")
        ui.print.assert_called_with("(empty)")
        wt = SimpleNamespace(worktree_name="sample", worktree_path=self.home / "sample", original_cwd=self.home)
        manager = session.worktree_manager
        manager.enter = AsyncMock(return_value=wt)
        manager.get_current_session.return_value = wt
        manager.exit = AsyncMock()
        await repl.handle_command("/wt enter sample")
        await repl.handle_command("/wt exit --remove --discard")
        manager.exit.assert_awaited_once_with("sample", action="remove", discard_changes=True)
        self.assertEqual(session.set_effective_cwd.call_args_list, [
            call(wt.worktree_path, include_workspace_root=True), call(self.home, include_workspace_root=False),
        ])
        ui.print.assert_called_with("Exited worktree: sample and removed it")
        self.assertTrue(await repl.handle_command("/quit"))

    async def test_compact_saves_records_resets_read_state_and_renders_stats(self):
        session = SimpleNamespace(
            config=SimpleNamespace(compact=Mock()), model=SimpleNamespace(context_window=None),
            registry=Mock(), is_main_thread=True, system_prompt="system", compact_state=Mock(),
            messages=[], read_file_state=Mock(), _summarize_context=AsyncMock(),
            _append_compact_records=Mock(), _save_snapshot=Mock(),
        )
        compacted = SimpleNamespace(records_to_append=["record"], tokens_before=100, tokens_after=50,
                                    utilization_after=0.125)
        ui = Mock()
        with patch("bigcode.modes.command_actions.apply_context_compact", return_value=compacted) as compact:
            await BigCodeRepl(session, ui=ui).handle_command("/c")
        self.assertTrue(compact.await_args.kwargs["force_auto"])
        self.assertEqual(compact.await_args.args[1].context_window, 128000)
        session._append_compact_records.assert_called_once_with(["record"])
        session.read_file_state.clear.assert_called_once()
        session._save_snapshot.assert_called_once()
        ui.print.assert_called_once_with("Compacted context: 100 -> 50 tokens (12.5%)")

    async def test_doctor_probe_calls_the_provider_probe_it_was_given(self):
        from bigcode.modes.doctor import DoctorReport, _check_provider_probe

        calls = []

        async def fake_probe(model, *, timeout, env):
            calls.append((model, timeout, env))
            return {}

        model = SimpleNamespace(api_key_env=None, default_headers={}, protocol="anthropic")
        report = DoctorReport(probe_enabled=True, active_model_ref="demo:model")
        await _check_provider_probe(model, report, probe=True, timeout=5.0, env={}, probe_provider=fake_probe)

        self.assertEqual(calls, [(model, 5.0, {})])
        self.assertEqual([(item.status, item.name) for item in report.items], [("OK", "probe")])

    def test_cli_reports_errors_and_lists_sessions_without_model_access(self):
        with patch("bigcode.cli.load_runtime_config", return_value=SimpleNamespace(project_state_dir=self.home)), \
             patch("bigcode.cli.AgentSession", return_value=SimpleNamespace(team_role=None)), \
             patch("sys.stdout", new_callable=io.StringIO) as output:
            main(["resume"])
            self.assertEqual(output.getvalue(), "No resumable sessions.\n")
            with self.assertRaisesRegex(SystemExit, "bigcode run requires a prompt argument"):
                main(["run"])
            with self.assertRaisesRegex(SystemExit, "--event-stream is currently supported only"):
                main(["repl", "--event-stream", "jsonl"])
            # The command opens the MCP manager for doctor and closes what it opened.
            manager = SimpleNamespace(close_all=AsyncMock())
            with patch("bigcode.cli.open_mcp", return_value=manager), \
                 patch("bigcode.cli.build_doctor_report", return_value=SimpleNamespace(has_errors=True)) as report, \
                 patch("bigcode.cli.render_doctor_report", return_value="problem\n"):
                with self.assertRaises(SystemExit) as exc:
                    main(["doctor", "--no-probe"])
                self.assertEqual(exc.exception.code, 1)
                self.assertTrue(output.getvalue().endswith("problem\n"))
                self.assertIs(report.await_args.kwargs["mcp_manager"], manager)
                manager.close_all.assert_awaited_once()
