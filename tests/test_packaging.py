"""Packaging guarantees: legacy import paths and call shapes, the package list and shipped resources.

The compatibility package is the single list of paths that existed before the layered layout.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.resources
import pkgutil
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import bigcode
import bigcode.__main__
import bigcode.agent
import bigcode.agent.history
import bigcode.agent.snapshot
import bigcode.cli
import bigcode.commands
import bigcode.config
import bigcode.context
import bigcode.context.messages
import bigcode.context.system_prompt
import bigcode.context.transcript
import bigcode.defaults
import bigcode.diagnostics
import bigcode.hooks
import bigcode.memory
import bigcode.mcp
import bigcode.models
import bigcode.plan
import bigcode.plugin
import bigcode.sandbox
import bigcode.skills
import bigcode.skills.parser
import bigcode.subagents
import bigcode.tasks
import bigcode.teams
import bigcode.tools
import bigcode.tui
import bigcode.ui
import bigcode.ui.repl
import bigcode.utils.ids
import bigcode.utils.jsonio
import bigcode.worktree

ROOT = Path(bigcode.__file__).resolve().parent
HERE = Path(__file__).resolve().parent
IGNORED = {".git", ".zcode", "tests", "__pycache__", "build", "dist"}


def legacy_modules() -> list[str]:
    """The module paths the package had before the layered layout, as recorded next to this test."""
    lines = (HERE / "legacy_modules.txt").read_text(encoding="utf-8").split("\n")
    return [line for line in lines if line and not line.startswith("#")]


class Workspace(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        (self.home / "settings.json").write_text('{"bigcode": {"mcp": {"enabled": false}}}', encoding="utf-8")


class LegacyPathTests(unittest.TestCase):
    def test_every_module_path_from_before_the_layout_change_still_imports(self) -> None:
        names = legacy_modules()

        self.assertGreater(len(names), 150)
        for name in names:
            with self.subTest(module=name):
                module = importlib.import_module(name)
                self.assertIs(sys.modules[name], module)

    def test_every_package_export_from_before_the_layout_change_is_still_exported(self) -> None:
        lines = (HERE / "legacy_exports.txt").read_text(encoding="utf-8").split("\n")
        entries = [line.split("\t") for line in lines if line and not line.startswith("#")]

        self.assertGreater(len(entries), 200)
        for module_name, name in entries:
            module = importlib.import_module(module_name)
            with self.subTest(module=module_name, name=name):
                self.assertTrue(hasattr(module, name))
                self.assertIn(name, getattr(module, "__all__", []))

    def test_forwarded_modules_are_the_current_ones(self) -> None:
        pairs = [
            ("bigcode.agent.events", "bigcode.engine.events"),
            ("bigcode.agent.gateway", "bigcode.engine.gateway"),
            ("bigcode.context.messages", "bigcode.coding.context.messages"),
            ("bigcode.tools.base", "bigcode.coding.tools.base"),
            ("bigcode.tasks.store", "bigcode.connections.storage.tasks"),
            ("bigcode.ui.repl", "bigcode.modes.repl"),
            ("bigcode.skills.builtin", "bigcode.connections.resources.skills"),
            ("bigcode.subagents.builtins", "bigcode.connections.resources.agents"),
            ("bigcode.teams.spawn_tmux", "bigcode.connections.process.panes.tmux"),
            ("bigcode.sandbox.bwrap", "bigcode.connections.process.sandbox"),
            ("bigcode.plugin.loader", "bigcode.connections.config.plugin_loader"),
        ]
        for legacy, current in pairs:
            with self.subTest(legacy=legacy):
                self.assertIs(importlib.import_module(legacy), importlib.import_module(current))

    def test_the_names_callers_reach_for_keep_their_identity(self) -> None:
        self.assertIs(bigcode.agent.AgentSession, bigcode.bootstrap.AgentSession)
        self.assertIs(bigcode.agent.AgentSession, importlib.import_module("bigcode.agent.session").AgentSession)
        self.assertIs(bigcode.tui.BigCodeTUI, bigcode.ui.BigCodeTUI)
        self.assertIs(importlib.import_module("bigcode.ui.repl").run_repl, importlib.import_module("bigcode.modes.repl").run_repl)
        self.assertIs(bigcode.tasks.TaskStore, importlib.import_module("bigcode.connections.storage.tasks").TaskStore)
        self.assertIs(bigcode.plan.PlanStore, importlib.import_module("bigcode.connections.storage.plan").PlanStore)
        self.assertIs(bigcode.teams.Mailbox, importlib.import_module("bigcode.connections.storage.teams").FileMailbox)
        self.assertIs(bigcode.worktree.WorktreeManager, importlib.import_module("bigcode.connections.git").WorktreeManager)
        self.assertIs(bigcode.mcp.McpClientManager, importlib.import_module("bigcode.connections.mcp").McpClientManager)
        self.assertIs(bigcode.__main__.main, bigcode.cli.main)

    def test_no_module_is_loaded_twice_under_different_names(self) -> None:
        # A legacy package must forward names, not hand the import system a path into the new
        # layout: otherwise a submodule is loaded a second time and its classes stop matching.
        for info in pkgutil.walk_packages(bigcode.__path__, "bigcode."):
            importlib.import_module(info.name)
        for name in legacy_modules():
            importlib.import_module(name)

        # One module object may be registered under both its current and its legacy name; that is
        # the forwarding working. What must not happen is two objects for the same file.
        by_file: dict[Path, set[int]] = {}
        for name, module in list(sys.modules.items()):
            file = getattr(module, "__file__", None)
            if name.startswith("bigcode") and file and not name.startswith("bigcode.compat"):
                by_file.setdefault(Path(file).resolve(), set()).add(id(module))
        twice = sorted(file.relative_to(ROOT).as_posix() for file, objects in by_file.items() if len(objects) > 1)

        self.assertEqual(twice, [])
        for name in (
            "main", "build_parser",
        ):
            self.assertTrue(callable(getattr(bigcode.cli, name)), name)
        for module_name, names in {
            "bigcode.agent": ["AgentSession", "serialize_agent_event", "TurnCompleted", "StatusEvent"],
            "bigcode.config": ["load_runtime_config", "RuntimeConfig", "ResolvedModel"],
            "bigcode.models": ["create_client", "LLMClient", "ClaudeCompatibleModelClient"],
            "bigcode.hooks": ["HookEngine", "Hook", "HookContext", "load_hooks", "HookConfigError"],
            "bigcode.plugin": ["load_plugins", "PluginLoadReport"],
            "bigcode.sandbox": ["derive_sandbox_config", "BubblewrapBuilder", "detect_platform", "SandboxConfig"],
            "bigcode.diagnostics": ["build_doctor_report", "render_doctor_report"],
            "bigcode.commands": ["CommandRegistry", "parse_command"],
            "bigcode.defaults": ["ensure_default_resources"],
            "bigcode.utils.jsonio": ["to_jsonable", "read_json_file", "write_json_file", "append_jsonl"],
            "bigcode.utils.ids": ["new_id", "safe_slug", "project_id_for_path"],
            "bigcode.agent.snapshot": ["list_session_snapshots", "SessionSnapshot", "load_session_snapshot"],
            "bigcode.tools": ["build_default_registry", "ToolRunner", "ToolExecutionContext"],
            "bigcode.context.messages": ["UserMessage", "AssistantMessage", "TextBlock"],
            "bigcode.memory": ["MemoryManager"],
            "bigcode.plan": ["PlanModeState"],
            "bigcode.teams": ["TeamManager", "create_message", "MailboxMessage"],
            "bigcode.subagents": ["AgentDef", "AgentLoader", "parse_agent_file"],
            "bigcode.skills": ["SkillRegistry", "load_skills"],
            "bigcode.worktree": ["WorktreeError", "validate_slug"],
        }.items():
            module = importlib.import_module(module_name)
            for name in names:
                self.assertTrue(hasattr(module, name), f"{module_name}.{name}")


class LegacyCallTests(Workspace):
    """The calls a script or test made before the layout change keep working without new arguments."""

    def test_skills_load_and_parse_from_disk(self) -> None:
        skills = bigcode.skills.load_skills([])
        self.assertEqual(sorted(skill.name for skill in skills.list()), ["code-review", "repo-map", "test-debug"])

        folder = self.root / "skills" / "demo"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: demo\ndescription: A demo skill.\n---\nBody text.\n", encoding="utf-8")

        skill = bigcode.skills.parser.parse_skill_file(folder / "SKILL.md", source="user")

        self.assertEqual((skill.name, skill.description), ("demo", "A demo skill."))
        self.assertIn("Body text.", skill.prompt_body)
        self.assertEqual(skill.resources, [])

    def test_agent_definitions_parse_and_load(self) -> None:
        path = self.root / "helper.md"
        path.write_text("---\nname: helper\ndescription: Helps out.\n---\nInstructions.\n", encoding="utf-8")

        agent = bigcode.subagents.parse_agent_file(path)
        loaded = bigcode.subagents.AgentLoader(str(self.root)).load_all()

        self.assertEqual((agent.agent_type, agent.when_to_use), ("helper", "Helps out."))
        self.assertEqual(agent.system_prompt.strip(), "Instructions.")
        self.assertIn("general-purpose", loaded)

    def test_a_team_can_be_created_and_messaged(self) -> None:
        manager = bigcode.teams.TeamManager(self.root / "state")

        team = manager.create_team("Demo Team", "lead")
        team.add_member(bigcode.teams.TeammateInfo("worker", "agent", "general", "model", "", "in-process", True))
        manager.save_team(team)
        mailbox = manager.get_mailbox(team.name)
        mailbox.write("agent", bigcode.teams.create_message("lead", "agent", "hello"))

        self.assertEqual(team.name, "demo-team")
        self.assertEqual(manager.get_team("demo-team").lead_agent_id, "lead")
        self.assertEqual([message.content for message in mailbox.consume("agent")], ["hello"])
        self.assertEqual(bigcode.teams.detect_backend(), "in-process")

    def test_shared_team_tasks_keep_their_store_and_file_format(self) -> None:
        from bigcode.teams import SharedTaskStore
        from bigcode.teams.shared_task import SharedTask, SharedTaskStore as DirectStore

        self.assertIs(bigcode.teams.SharedTask, SharedTask)
        self.assertIs(SharedTaskStore, DirectStore)
        store = SharedTaskStore(self.root / "team" / "tasks.json")
        created = store.create("First", description="One", assignee="dev", blocks=["2"], blocked_by=["0"], created_by="lead")

        self.assertEqual(
            created.to_dict(),
            {
                "id": "1", "title": "First", "description": "One", "status": "pending",
                "assignee": "dev", "blocks": ["2"], "blocked_by": ["0"], "created_by": "lead",
            },
        )
        store.update("1", status="done", add_blocks=["3"])

        reopened = SharedTaskStore(self.root / "team" / "tasks.json")
        task = reopened.get("1")
        self.assertIsInstance(task, SharedTask)
        self.assertEqual((task.status, task.blocks), ("done", ["2", "3"]))
        self.assertEqual([item.id for item in reopened.list_tasks(assignee="dev")], ["1"])

    def test_team_transcripts_save_and_load_from_disk(self) -> None:
        from bigcode.teams.transcript import load_transcript, save_transcript

        messages = [
            bigcode.context.UserMessage("hello"),
            bigcode.context.AssistantMessage([bigcode.context.TextBlock(text="hi")]),
        ]
        path = save_transcript(self.root / "team", "agent-1", messages)

        loaded = load_transcript(self.root / "team", "agent-1")
        self.assertEqual(path, self.root / "team" / "transcripts" / "agent-1.jsonl")
        self.assertEqual([message.content[0].text for message in loaded], ["hello", "hi"])
        self.assertIsNone(load_transcript(self.root / "team", "missing"))

    def test_a_command_hook_runs_locally(self) -> None:
        hook = bigcode.hooks.Hook("greet", "turn_start", bigcode.hooks.Action("command", command="echo legacy"))
        engine = bigcode.hooks.HookEngine([hook])

        asyncio.run(engine.run_hooks("turn_start", bigcode.hooks.HookContext()))

        self.assertEqual([(note.output, note.success) for note in engine.drain_notifications()], [("legacy", True)])

    def test_transcripts_and_history_write_to_disk(self) -> None:
        path = self.root / "other" / "t.jsonl"
        bigcode.context.transcript.Transcript(path).append(bigcode.context.UserMessage("first"))
        history = self.root / "history"
        bigcode.agent.history.SessionHistory(history, "s").append_message(bigcode.context.UserMessage("second"))

        replayed = bigcode.context.transcript.Transcript(path).replay()
        self.assertEqual([message.content[0].text for message in replayed.messages], ["first"])
        # Without live state to save, history only appends to the transcript; the resumable index falls back to it.
        items = bigcode.agent.snapshot.list_session_snapshots(history)
        self.assertEqual([(item.session_id, item.message_count, item.snapshot_path) for item in items], [("s", 1, None)])

    def test_the_system_prompt_reads_instruction_files(self) -> None:
        (self.root / "BIGCODE.md").write_text("# Rules\nBe brief.\n", encoding="utf-8")

        parts = bigcode.context.system_prompt.build_system_prompt(
            cwd=self.root, tool_names=["Read"], instruction_paths=[self.root / "BIGCODE.md"],
        )

        self.assertIn("Be brief.", parts.instructions)
        self.assertIn("Read", parts.dynamic)
        config = SimpleNamespace(cwd=self.root, repo_root=self.root, permission_context=SimpleNamespace(mode="default"), default_model_ref=None)
        context = bigcode.context.system_prompt.build_environment_context(config=config, registry=None)
        self.assertIn(f"- Repository root: {self.root}", context)

    def test_doctor_report_builds_with_local_adapters(self) -> None:
        config = bigcode.config.load_runtime_config(self.root, env={"BIGCODE_HOME": str(self.home)})

        report = asyncio.run(bigcode.diagnostics.build_doctor_report(config, probe=False, mcp_manager=object()))

        self.assertTrue(bigcode.diagnostics.render_doctor_report(report).startswith("BigCode doctor"))

    def test_stores_and_helpers_keep_their_old_signatures(self) -> None:
        self.assertEqual(bigcode.tasks.create_task(self.root, "list", {"subject": "s"}).subject, "s")
        self.assertEqual(bigcode.tasks.get_task(self.root, "list", "1").subject, "s")
        self.assertEqual(bigcode.tasks.TaskStore(self.root).list_tasks("list")[0].subject, "s")

        plan = bigcode.plan.PlanStore(self.root)
        self.assertEqual(plan.read("s"), None)
        plan.write("s", "# Plan")
        self.assertEqual(plan.read("s"), "# Plan")

        memory = bigcode.memory.MemoryManager.for_config(SimpleNamespace(bigcode_home=self.root, repo_root=self.root))
        self.assertEqual(memory.load_index_for_prompt(), "")

        self.assertIsInstance(bigcode.sandbox.detect_platform(), str)
        self.assertIsNone(bigcode.worktree.validate_slug("good-name"))
        self.assertTrue(bigcode.worktree.flatten_slug("A B"))

        path = self.root / "data.json"
        bigcode.utils.jsonio.write_json_file(path, {"where": self.root, "when": 3})
        self.assertEqual(bigcode.utils.jsonio.read_json_file(path), ({"where": str(self.root), "when": 3}, None))

        self.assertEqual(bigcode.utils.ids.safe_slug("A name!"), "A-name")
        self.assertTrue(bigcode.utils.ids.new_id("x").startswith("x_"))


class PackageTests(unittest.TestCase):
    def test_declared_packages_match_the_tree(self) -> None:
        pyproject = ROOT / "pyproject.toml"
        if not pyproject.is_file():
            self.skipTest("not running from a checkout")
        block = pyproject.read_text(encoding="utf-8").split("packages = [", 1)[1].split("]", 1)[0]
        declared = set(re.findall(r'"([^"]+)"', block))

        found = {"bigcode"}
        for init in ROOT.rglob("__init__.py"):
            relative = init.relative_to(ROOT)
            if init.parent != ROOT and not IGNORED & set(relative.parts[:-1]):
                found.add("bigcode." + ".".join(relative.parts[:-1]))

        self.assertEqual(declared, found)

    def test_every_source_file_belongs_to_a_declared_package(self) -> None:
        # A file in a directory without __init__.py belongs to no package, so a wheel leaves it
        # out without a word, although it keeps working from a checkout or an editable install.
        pyproject = ROOT / "pyproject.toml"
        if not pyproject.is_file():
            self.skipTest("not running from a checkout")
        block = pyproject.read_text(encoding="utf-8").split("packages = [", 1)[1].split("]", 1)[0]
        declared = set(re.findall(r'"([^"]+)"', block))

        orphans = []
        for source in ROOT.rglob("*.py"):
            parts = source.relative_to(ROOT).parts[:-1]
            if not parts or IGNORED & set(parts) or any(part.endswith(("egg-info", "__pycache__")) for part in parts):
                continue
            # Root modules such as cli.py are picked up by setuptools on their own.
            if ".".join(("bigcode", *parts)) not in declared:
                orphans.append(source.relative_to(ROOT).as_posix())

        self.assertEqual(orphans, [])

    def test_builtin_skills_and_agents_are_shipped_resources(self) -> None:
        skills = importlib.resources.files("bigcode.connections.resources.skills")
        agents = importlib.resources.files("bigcode.connections.resources.agents")

        self.assertEqual(
            sorted(item.name for item in skills.iterdir() if item.is_dir() and (item / "SKILL.md").is_file()),
            ["code-review", "repo-map", "test-debug"],
        )
        self.assertEqual(
            sorted(item.name for item in agents.iterdir() if item.name.endswith(".md")),
            ["explore.md", "general-purpose.md", "plan.md", "verification.md"],
        )

    def test_the_root_of_the_package_is_the_repository(self) -> None:
        if not (ROOT / "pyproject.toml").is_file():
            self.skipTest("not running from a checkout")
        # The repository root is the package: one directory per layer and no nested bigcode/ folder.
        layers = sorted(
            path.name for path in ROOT.iterdir()
            if path.is_dir() and not path.name.startswith((".", "__")) and not path.name.endswith("egg-info")
            and path.name not in {"tests", "build", "dist"}
        )

        self.assertEqual(layers, ["coding", "compat", "connections", "engine", "models", "modes", "ui"])
        self.assertFalse((ROOT / "bigcode").exists())


if __name__ == "__main__":
    unittest.main()
