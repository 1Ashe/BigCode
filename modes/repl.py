from __future__ import annotations

import asyncio
import signal
import sys
import threading
from typing import Any

from bigcode.modes.commands import CommandContext, CommandRegistry, parse_command
from bigcode.modes.commands.handlers import register_all_commands, register_skill_commands

from bigcode.ui import BigCodePromptUI, BigCodeStreamRenderer, BigCodeTUI, read_yes_no_plain
from bigcode.ui.interaction import read_plan_approval, read_questions

_LEAD_MAILBOX_POLL_INTERVAL = 0.5


class BigCodeRepl:

    def __init__(self, session: Any, *, ui: BigCodeTUI | None = None) -> None:
        self.session = session
        self.ui = ui or BigCodeTUI(enabled=True)
        self.command_registry = CommandRegistry()
        register_all_commands(self.command_registry)
        self._dynamic_skill_command_names: set[str] = set()
        self.refresh_skill_commands()
        self.prompt_ui: BigCodePromptUI | None = None
        self._terminal_input_busy = threading.Event()
        self._terminal_input_lock = asyncio.Lock()
        self._renderer: BigCodeStreamRenderer | None = None
        self._lead_mailbox_poll_interval = _LEAD_MAILBOX_POLL_INTERVAL

    async def run(self) -> None:
        restore_terminal = _capture_terminal_restore(force_sane=True)
        await self.session.start()
        self.ui.header(self.session.session_id, self.session.model_ref)
        if self.session.config.config_errors:
            self.ui.warning("Config warnings:")
            for err in self.session.config.config_errors:
                self.ui.print(f"  - {err}")
        if not self.session.model_ref:
            self.ui.warning("No model configured. Add .bigcode/models.json with default_model before asking model-backed questions.")
        previous_tool = getattr(self.session, "approval_callback", None)
        previous_plan = getattr(self.session, "plan_approval_callback", None)
        previous_questions = getattr(self.session, "question_callback", None)
        self.session.approval_callback = self.approve_tool_action
        self.session.plan_approval_callback = self.approve_plan_action
        self.session.question_callback = self.ask_questions_action
        try:
            if not sys.stdin.isatty():
                await self._run_piped_stdin()
                return
            await self._run_tty_loop()
        finally:
            self.session.approval_callback = previous_tool
            self.session.plan_approval_callback = previous_plan
            self.session.question_callback = previous_questions
            shutdown = getattr(self.session, "shutdown", None)
            try:
                if shutdown is not None:
                    await shutdown()
            finally:
                restore_terminal()

    async def _run_piped_stdin(self) -> None:
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("/"):
                should_exit = await self.handle_command(line)
                if should_exit:
                    break
                continue
            try:
                await self.run_turn(line, allow_escape_cancel=False)
            except Exception as exc:
                self.ui.error(format_exception(exc))
                continue

    async def _run_tty_loop(self) -> None:
        restore_terminal = _capture_terminal_restore(force_sane=True)
        try:
            self.prompt_ui = BigCodePromptUI(history_path=self._repl_history_path(), command_registry=self.command_registry)
        except RuntimeError as exc:
            self.ui.error(str(exc))
            restore_terminal()
            return
        try:
            while True:
                try:
                    source, line = await self._read_next_tty_input()
                except (EOFError, KeyboardInterrupt):
                    self.ui.print()
                    break
                if source == "user":
                    line = line.strip()
                    if not line:
                        continue
                    self.ui.print(f"You: {line}")
                    if line.startswith("/"):
                        should_exit = await self.handle_command(line)
                        if should_exit:
                            break
                        continue
                else:
                    line = line.strip()
                    if not line:
                        continue
                    self.ui.print(line)
                try:
                    await self.run_turn(line, allow_escape_cancel=True)
                except Exception as exc:
                    self.ui.error(format_exception(exc))
                    continue
                self.ui.print()
        finally:
            restore_terminal()

    async def _read_next_tty_input(self) -> tuple[str, str]:
        if self.prompt_ui is None:
            raise RuntimeError("Prompt UI is not initialized.")
        if not self._should_watch_lead_mailbox():
            return "user", await self.prompt_ui.read_prompt()

        prompt_task = asyncio.create_task(self.prompt_ui.read_prompt())
        mailbox_task = asyncio.create_task(self._wait_for_lead_mailbox_notification())
        try:
            done, _ = await asyncio.wait(
                {prompt_task, mailbox_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if prompt_task in done:
                return "user", prompt_task.result()
            notification = mailbox_task.result()
            prompt_task.cancel()
            await asyncio.gather(prompt_task, return_exceptions=True)
            return "team-notification", notification
        finally:
            for task in (prompt_task, mailbox_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(prompt_task, mailbox_task, return_exceptions=True)

    def _should_watch_lead_mailbox(self) -> bool:
        return (
            getattr(self.session, "team_role", None) == "lead"
            and getattr(self.session, "team_manager", None) is not None
        )

    async def _wait_for_lead_mailbox_notification(self) -> str:
        while True:
            if self._renderer is None and not self._terminal_input_busy.is_set():
                notification = self._drain_lead_mailbox_notification()
                if notification:
                    return notification
            await asyncio.sleep(self._lead_mailbox_poll_interval)

    def _drain_lead_mailbox_notification(self) -> str:
        manager = getattr(self.session, "team_manager", None)
        drain = getattr(manager, "drain_lead_mailbox", None)
        if not callable(drain):
            return ""
        notifications = [note for note in drain() if str(note).strip()]
        return "\n\n".join(notifications)

    def _repl_history_path(self) -> Any:
        return self.session.config.project_state_dir / "repl_history"

    async def approve_tool_action(self, line: str) -> bool:
        return await self.run_terminal_interaction(lambda: read_yes_no_plain(f"{line} [y/N] "))

    async def approve_plan_action(self, plan: str, plan_file: str) -> dict:
        return await self.run_terminal_interaction(lambda: read_plan_approval(plan, plan_file, ui=self.ui))

    async def ask_questions_action(self, questions: list[dict[str, Any]]) -> list[dict]:
        return await self.run_terminal_interaction(lambda: read_questions(questions))

    async def run_terminal_interaction(self, callback: Any) -> Any:
        async with self._terminal_input_lock:
            if self._renderer:
                self._renderer._clear_status()
            self._terminal_input_busy.set()
            try:
                if sys.stdin.isatty() and sys.platform != "win32":
                    await asyncio.sleep(0.12)
                return await asyncio.to_thread(callback)
            finally:
                self._terminal_input_busy.clear()

    async def run_turn(self, prompt: str, *, allow_escape_cancel: bool) -> None:
        renderer = BigCodeStreamRenderer(self.ui)
        self._renderer = renderer

        async def consume() -> None:
            async for event in self.session.run_turn_stream(prompt):
                renderer.handle(event)

        self.session.abort_event.clear()
        task = asyncio.create_task(consume())
        restore_terminal = _capture_terminal_restore()

        def _sigint_handler() -> None:
            renderer.close()
            self.session.abort_event.set()
            task.cancel()

        loop = asyncio.get_running_loop()
        try:
            loop.add_signal_handler(signal.SIGINT, _sigint_handler)
        except NotImplementedError:
            pass

        watcher: asyncio.Task[None] | None = None
        if allow_escape_cancel and sys.stdin.isatty():
            watcher = asyncio.create_task(self._watch_escape_cancel(task))
        try:
            await task
        except asyncio.CancelledError:
            self.session.abort_event.set()
        finally:
            try:
                loop.remove_signal_handler(signal.SIGINT)
            except (NotImplementedError, RuntimeError):
                pass
            if watcher and not watcher.done():
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            renderer.close()
            restore_terminal()
            self.session.abort_event.clear()
            self._renderer = None

    async def _watch_escape_cancel(self, task: asyncio.Task[Any]) -> None:
        if sys.platform == "win32":
            return
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        cbreak_active = False

        def enter_cbreak() -> None:
            nonlocal cbreak_active
            if not cbreak_active:
                tty.setcbreak(fd)
                cbreak_active = True

        def restore_terminal() -> None:
            nonlocal cbreak_active
            if cbreak_active:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                cbreak_active = False

        try:
            while not task.done():
                if self._terminal_input_busy.is_set():
                    restore_terminal()
                    await asyncio.sleep(0.1)
                    continue
                enter_cbreak()
                ready, _, _ = await asyncio.to_thread(select.select, [sys.stdin], [], [], 0.1)
                if self._terminal_input_busy.is_set():
                    restore_terminal()
                    continue
                if ready and sys.stdin.read(1) == "\x1b":
                    self.session.abort_event.set()
                    task.cancel()
                    return
        finally:
            restore_terminal()

    async def handle_command(self, line: str) -> bool:
        name, args, is_command = parse_command(line)
        if not is_command:
            return False
        if not name:
            await self.command_registry.find("help").handler(self._command_context(""))
            return False
        command = self.command_registry.find(name)
        if command is None:
            self.ui.print(f"Unknown command: /{name}")
            return False
        result = await command.handler(self._command_context(args))
        return bool(result)

    def _command_context(self, args: str) -> CommandContext:
        return CommandContext(args=args, session=self.session, ui=self.ui, repl=self)

    def refresh_skill_commands(self) -> None:
        for name in list(self._dynamic_skill_command_names):
            self.command_registry.unregister(name)
        self._dynamic_skill_command_names.clear()
        registry = getattr(self.session, "skill_registry", None)
        if registry is None:
            return
        skills = [(skill.name, skill.description) for skill in registry.list()]
        added = register_skill_commands(self.command_registry, skills)
        self._dynamic_skill_command_names.update(added)

    def status_rows(self) -> dict[str, Any]:
        return self._status_rows()

    def _status_rows(self) -> dict[str, Any]:
        rows: dict[str, Any] = {
            "session": self.session.session_id,
            "cwd": getattr(self.session, "effective_cwd", self.session.config.cwd),
            "model": self.session.model_ref,
            "protocol": self.session.model_protocol_label(),
            "permission mode": self.session.permission_context.mode,
            "messages": len(self.session.messages),
            "loaded skills": ", ".join(sorted(self.session.loaded_skills)) if self.session.loaded_skills else "(none)",
            "active skills": ", ".join(self.session.active_skill_names()) if hasattr(self.session, "active_skill_names") and self.session.active_skill_names() else "(none)",
        }
        if self.session.last_verification:
            rows["last verification"] = f"{self.session.last_verification.get('command')} (exit {self.session.last_verification.get('exit_code')})"
        rows["fastmcp available"] = self.session.mcp_manager.fastmcp_available
        return rows


async def run_repl(session: Any) -> None:
    await BigCodeRepl(session).run()


def format_exception(exc: Exception) -> str:
    return str(exc).strip() or exc.__class__.__name__


def _capture_terminal_restore(*, force_sane: bool = False) -> Any:
    if sys.platform == "win32" or not sys.stdin.isatty():
        return lambda: None
    try:
        import termios

        fd = sys.stdin.fileno()
        settings = termios.tcgetattr(fd)
    except Exception:
        return lambda: None

    restored = False

    def restore() -> None:
        nonlocal restored
        if restored:
            return
        restored = True
        try:
            target = list(settings)
            if force_sane:
                target = _sane_terminal_settings(termios, target)
            termios.tcsetattr(fd, termios.TCSADRAIN, target)
        except Exception:
            pass

    return restore


def _sane_terminal_settings(termios: Any, settings: list[Any]) -> list[Any]:
    sane = list(settings)
    sane[3] |= termios.ECHO | termios.ICANON | termios.ISIG
    if hasattr(termios, "IEXTEN"):
        sane[3] |= termios.IEXTEN
    if hasattr(termios, "ICRNL"):
        sane[0] |= termios.ICRNL
    if hasattr(termios, "OPOST"):
        sane[1] |= termios.OPOST
    return sane
