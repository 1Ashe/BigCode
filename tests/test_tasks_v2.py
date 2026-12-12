from __future__ import annotations

import asyncio
from contextlib import suppress
import multiprocessing
import tempfile
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from bigcode.engine.events import TurnCompleted
from bigcode.coding.context.builder import ContextBuildDeps, build_dynamic_attachments
from bigcode.coding.context.messages import AssistantMessage, ToolUseBlock
from bigcode.coding.tasks import (
    CLAIM_AGENT_BUSY,
    CLAIM_ALREADY_CLAIMED,
    CLAIM_ALREADY_RESOLVED,
    CLAIM_BLOCKED,
    CLAIM_CLAIMED,
)
from bigcode.coding.tool_services import TeamService
from bigcode.coding.tools.ports import ToolIdentity, ToolServices
from bigcode.connections.storage.tasks import TaskStore
from bigcode.coding.teams.manager import TeamManager
from bigcode.connections.process.backend_detect import detect_backend
from bigcode.connections.storage.teams import FileMailbox, TeamFileStore
from bigcode.coding.teams.spawn_inprocess import _claim_next_available_task, spawn_inprocess_teammate
from bigcode.coding.tools import ToolExecutionContext, ToolRunner, ToolUse, build_default_registry
from bigcode.coding.tools.permissions import ToolPermissionContext
from bigcode.coding.tools.read_file_state import ReadFileState
from bigcode.coding.tools.task_create import TaskCreateInput, TaskCreateTool
from bigcode.coding.tools.task_get import TaskGetInput, TaskGetTool
from bigcode.coding.tools.task_list import TaskListInput, TaskListTool
from bigcode.coding.tools.task_update import TaskUpdateInput, TaskUpdateTool
from bigcode.coding.tools.team_create import TeamCreateInput, TeamCreateTool


def _create_task_worker(project_state_dir: str, count: int) -> None:
    store = TaskStore(project_state_dir)
    for idx in range(count):
        store.create_task("shared", {"subject": f"worker task {idx}"})


def _claim_task_worker(project_state_dir: str, claimant: str, queue: multiprocessing.Queue) -> None:
    result = TaskStore(project_state_dir).claim_task("shared", "1", claimant)
    queue.put((claimant, result.claimed, result.reason))


def _idle_claim_task_worker(project_state_dir: str, claimant: str, queue: multiprocessing.Queue) -> None:
    agent = SimpleNamespace(
        task_list_id="team",
        config=SimpleNamespace(project_state_dir=Path(project_state_dir)),
        services=SimpleNamespace(task_store=TaskStore),
    )
    task = _claim_next_available_task(agent, claimant)
    queue.put((claimant, task.id if task is not None else None))


class TaskStoreV2Tests(TestCase):
    def test_create_writes_one_json_file_and_preserves_highwatermark(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(Path(td))
            first = store.create_task("list", {"subject": "First", "description": "Details"})

            task_path = Path(td) / "tasks" / "list" / "1.json"
            self.assertEqual(first.id, "1")
            self.assertTrue(task_path.exists())
            self.assertEqual(store.get_task("list", "1").subject, "First")

            self.assertTrue(store.delete_task("list", "1"))
            second = store.create_task("list", {"subject": "Second"})
            self.assertEqual(second.id, "2")

            store.reset_task_list("list")
            third = store.create_task("list", {"subject": "Third"})
            self.assertEqual(third.id, "3")

    def test_concurrent_create_and_claim_are_locked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            processes = [
                multiprocessing.Process(target=_create_task_worker, args=(td, 5))
                for _ in range(4)
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(10)
                self.assertEqual(process.exitcode, 0)

            tasks = TaskStore(td).list_tasks("shared")
            self.assertEqual(len(tasks), 20)
            self.assertEqual([task.id for task in tasks], [str(idx) for idx in range(1, 21)])

            queue: multiprocessing.Queue = multiprocessing.Queue()
            claimers = [
                multiprocessing.Process(target=_claim_task_worker, args=(td, "alice", queue)),
                multiprocessing.Process(target=_claim_task_worker, args=(td, "bob", queue)),
            ]
            for process in claimers:
                process.start()
            for process in claimers:
                process.join(10)
                self.assertEqual(process.exitcode, 0)

            results = [queue.get(timeout=2), queue.get(timeout=2)]
            self.assertEqual(sum(1 for _, claimed, _ in results if claimed), 1)

    def test_claim_respects_blockers_completed_and_busy_agents(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(td)
            first = store.create_task("list", {"subject": "First"})
            second = store.create_task("list", {"subject": "Second"})
            store.block_task("list", first.id, second.id)

            blocked = store.claim_task("list", second.id, "worker")
            self.assertFalse(blocked.claimed)
            self.assertEqual(blocked.reason, CLAIM_BLOCKED)

            claimed = store.claim_task("list", first.id, "worker")
            self.assertTrue(claimed.claimed)
            self.assertEqual(claimed.reason, CLAIM_CLAIMED)

            store.update_task("list", first.id, {"status": "completed"})
            resolved = store.claim_task("list", first.id, "worker")
            self.assertFalse(resolved.claimed)
            self.assertEqual(resolved.reason, CLAIM_ALREADY_RESOLVED)

            third = store.create_task("list", {"subject": "Third", "owner": "worker"})
            busy = store.claim_task("list", second.id, "worker", check_agent_busy=True)
            self.assertFalse(busy.claimed)
            self.assertEqual(busy.reason, CLAIM_AGENT_BUSY)

            store.update_task("list", third.id, {"status": "completed"})
            available = store.claim_task("list", second.id, "worker", check_agent_busy=True)
            self.assertTrue(available.claimed)

    def test_claim_rejects_task_owned_by_someone_else(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(td)
            task = store.create_task("list", {"subject": "Owned", "owner": "alice"})

            result = store.claim_task("list", task.id, "bob")

            self.assertFalse(result.claimed)
            self.assertEqual(result.reason, CLAIM_ALREADY_CLAIMED)
            self.assertEqual(result.owner, "alice")
            self.assertEqual(store.get_task("list", task.id).owner, "alice")

    def test_delete_task_cleans_dependency_references_and_preserves_highwatermark(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(td)
            first = store.create_task("list", {"subject": "First"})
            second = store.create_task("list", {"subject": "Second"})
            store.block_task("list", first.id, second.id)

            self.assertTrue(store.delete_task("list", second.id))

            updated_first = store.get_task("list", first.id)
            self.assertEqual(updated_first.blocks, [])
            self.assertEqual((Path(td) / "tasks" / "list" / ".highwatermark").read_text(encoding="utf-8"), "2")
            third = store.create_task("list", {"subject": "Third"})
            self.assertEqual(third.id, "3")

    def test_metadata_update_merges_and_none_deletes_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(td)
            task = store.create_task("list", {"subject": "Meta", "metadata": {"keep": 1, "drop": 2}})

            updated = store.update_task("list", task.id, {"metadata": {"keep": 3, "drop": None, "new": 4}})

            self.assertEqual(updated.metadata, {"keep": 3, "new": 4})

    def test_legacy_title_and_assignee_fields_are_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            task_dir = Path(td) / "tasks" / "legacy"
            task_dir.mkdir(parents=True)
            (task_dir / ".highwatermark").write_text("7", encoding="utf-8")
            (task_dir / "7.json").write_text(
                '{"id":"7","title":"Legacy title","assignee":"alice","status":"pending"}',
                encoding="utf-8",
            )

            task = TaskStore(td).get_task("legacy", "7")
            self.assertIsNotNone(task)
            self.assertEqual(task.subject, "Legacy title")
            self.assertEqual(task.owner, "alice")


class TaskToolV2Tests(TestCase):
    def _ctx(
        self,
        project_state_dir: Path,
        task_list_id: str = "session-list",
        *,
        session_id: str = "session-1",
        teammate_name: str | None = None,
        team_role: str | None = None,
    ) -> ToolExecutionContext:
        session = SimpleNamespace(
            session_id=session_id,
            task_list_id=task_list_id,
            teammate_name=teammate_name,
            team_role=team_role,
            config=SimpleNamespace(project_state_dir=project_state_dir),
        )
        return ToolExecutionContext(
            cwd=project_state_dir,
            workspace_roots=[project_state_dir],
            permission_context=ToolPermissionContext(mode="default", should_avoid_permission_prompts=True),
            read_file_state=ReadFileState(),
            abort_event=Event(),
            session_id=session_id,
            project_state_dir=project_state_dir,
            services=ToolServices(
                identity=lambda: ToolIdentity(
                    task_list_id=task_list_id, team_role=team_role, teammate_name=teammate_name, session_id=session_id
                ),
                open_tasks=TaskStore,
            ),
        )

    def test_default_registry_includes_task_tools(self) -> None:
        names = {tool.name for tool in build_default_registry().list_tools()}
        self.assertTrue({"TaskCreate", "TaskGet", "TaskUpdate", "TaskList"}.issubset(names))

    def test_tools_work_in_regular_session_without_team_manager(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(Path(td))

            created = asyncio.run(
                TaskCreateTool().call(TaskCreateInput(subject="Implement feature", description="Do the work"), ctx)
            )
            task_id = created.data["task"]["id"]
            self.assertEqual(created.data["task_list_id"], "session-list")

            listed = asyncio.run(TaskListTool().call(TaskListInput(), ctx))
            self.assertEqual([task["id"] for task in listed.data["tasks"]], [task_id])
            self.assertEqual(listed.data["available_task_ids"], [task_id])

            updated = asyncio.run(
                TaskUpdateTool().call(TaskUpdateInput(id=task_id, owner="agent", status="completed"), ctx)
            )
            self.assertTrue(updated.data["updated"])
            self.assertEqual(updated.data["task"]["status"], "completed")
            self.assertEqual(updated.data["task"]["owner"], "agent")

            fetched = asyncio.run(TaskGetTool().call(TaskGetInput(id=task_id), ctx))
            self.assertEqual(fetched.data["task"]["subject"], "Implement feature")

    def test_update_not_found_is_tool_data_not_exception(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            result = asyncio.run(
                TaskUpdateTool().call(TaskUpdateInput(id="999", status="completed"), self._ctx(Path(td)))
            )
            self.assertFalse(result.data["updated"])
            self.assertEqual(result.data["reason"], "not_found")

    def test_in_progress_auto_claims_regular_session_owner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(Path(td), session_id="regular-session")
            created = asyncio.run(TaskCreateTool().call(TaskCreateInput(subject="Do work"), ctx))
            task_id = created.data["task"]["id"]

            updated = asyncio.run(TaskUpdateTool().call(TaskUpdateInput(id=task_id, status="in_progress"), ctx))

            self.assertTrue(updated.data["updated"])
            self.assertEqual(updated.data["task"]["owner"], "regular-session")
            self.assertEqual(updated.data["task"]["status"], "in_progress")

    def test_in_progress_auto_claims_team_teammate_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(
                Path(td),
                task_list_id="team",
                session_id="teammate-writer-1",
                teammate_name="writer-1",
                team_role="teammate",
            )
            created = asyncio.run(TaskCreateTool().call(TaskCreateInput(subject="Draft"), ctx))
            task_id = created.data["task"]["id"]

            updated = asyncio.run(TaskUpdateTool().call(TaskUpdateInput(id=task_id, status="in_progress"), ctx))

            self.assertTrue(updated.data["updated"])
            self.assertEqual(updated.data["task"]["owner"], "writer-1")
            self.assertEqual(updated.data["task"]["status"], "in_progress")

    def test_in_progress_allows_task_already_assigned_to_current_teammate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(Path(td), task_list_id="team", teammate_name="writer-1", team_role="teammate")
            created = asyncio.run(TaskCreateTool().call(TaskCreateInput(subject="Draft", owner="writer-1"), ctx))
            task_id = created.data["task"]["id"]

            updated = asyncio.run(TaskUpdateTool().call(TaskUpdateInput(id=task_id, status="in_progress"), ctx))

            self.assertTrue(updated.data["updated"])
            self.assertEqual(updated.data["task"]["owner"], "writer-1")
            self.assertEqual(updated.data["task"]["status"], "in_progress")

    def test_in_progress_rejects_task_owned_by_another_agent_without_tool_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(Path(td), task_list_id="team", teammate_name="writer-1", team_role="teammate")
            created = asyncio.run(TaskCreateTool().call(TaskCreateInput(subject="Draft", owner="writer-2"), ctx))
            task_id = created.data["task"]["id"]

            run = asyncio.run(
                ToolRunner(build_default_registry()).run_one(
                    ToolUse("toolu_claim", "TaskUpdate", {"id": task_id, "status": "in_progress"}),
                    ctx,
                )
            )

            self.assertFalse(run.is_error)
            self.assertIsNotNone(run.output)
            self.assertFalse(run.output.data["updated"])
            self.assertEqual(run.output.data["reason"], CLAIM_ALREADY_CLAIMED)
            task = TaskStore(td).get_task("team", task_id)
            self.assertEqual(task.owner, "writer-2")
            self.assertEqual(task.status, "pending")

    def test_explicit_owner_update_reassigns_without_claim_checks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(Path(td), task_list_id="team", teammate_name="writer-1", team_role="teammate")
            created = asyncio.run(TaskCreateTool().call(TaskCreateInput(subject="Draft", owner="writer-2"), ctx))
            task_id = created.data["task"]["id"]

            updated = asyncio.run(TaskUpdateTool().call(TaskUpdateInput(id=task_id, owner="writer-1"), ctx))

            self.assertTrue(updated.data["updated"])
            self.assertEqual(updated.data["task"]["owner"], "writer-1")
            self.assertEqual(updated.data["task"]["status"], "pending")


class TaskReminderV2Tests(TestCase):
    def test_task_reminder_lists_tasks_and_suppresses_recent_task_tool_use(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(td)
            store.create_task("list", {"subject": "Do important work"})

            deps = ContextBuildDeps(
                session_id="s1",
                cwd=Path(td),
                instruction_paths=[],
                tool_names=["TaskCreate", "TaskGet", "TaskUpdate", "TaskList"],
                project_state_dir=td,
                task_list_id="list",
                task_store=TaskStore(td),
            )
            reminders = [att for att in build_dynamic_attachments(deps) if att.type == "task_reminder"]
            self.assertEqual(len(reminders), 1)
            self.assertIn("#1 [pending] Do important work", reminders[0].text)
            self.assertIn("Do not mention this reminder", reminders[0].text)

            deps.messages = [AssistantMessage([ToolUseBlock(id="toolu_1", name="TaskList", input={})])]
            self.assertFalse([att for att in build_dynamic_attachments(deps) if att.type == "task_reminder"])


class TeamTaskV2Tests(TestCase):
    def test_team_create_switches_lead_to_sanitized_shared_task_list(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state"
            manager = TeamManager(state, files=TeamFileStore(), detect_backend=detect_backend)
            session = SimpleNamespace(
                session_id="lead",
                config=SimpleNamespace(project_state_dir=state, teammate_mode="", coordinator_mode=False),
                team_manager=manager,
                non_interactive=True,
                team_name=None,
                teammate_name=None,
                team_role=None,
                registry=None,
                runner=None,
                coordinator_mode=False,
                _inject_team_workflow_reminder=lambda: None,
                services=SimpleNamespace(task_store=TaskStore),
            )
            ctx = SimpleNamespace(services=ToolServices(teams=TeamService(session, None)))

            result = asyncio.run(TeamCreateTool().call(TeamCreateInput(team_name="Story Writers"), ctx))

            self.assertEqual(result.data["team_name"], "story-writers")
            self.assertEqual(result.data["task_list_id"], "story-writers")
            self.assertEqual(session.task_list_id, "story-writers")
            self.assertTrue((state / "tasks" / "story-writers" / ".lock").exists())
            self.assertFalse((state / "teams" / "story-writers" / "tasks.json").exists())

    def test_inprocess_teammate_claims_lowest_available_task(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(td)
            blocker = store.create_task("team", {"subject": "Blocker"})
            blocked = store.create_task("team", {"subject": "Blocked"})
            available = store.create_task("team", {"subject": "Available"})
            store.block_task("team", blocker.id, blocked.id)

            agent = SimpleNamespace(
                task_list_id="team",
                config=SimpleNamespace(project_state_dir=Path(td)),
                services=SimpleNamespace(task_store=TaskStore),
            )
            claimed = _claim_next_available_task(agent, "alice")

            self.assertIsNotNone(claimed)
            self.assertEqual(claimed.id, blocker.id)
            updated = store.get_task("team", blocker.id)
            self.assertEqual(updated.owner, "alice")
            self.assertEqual(updated.status, "in_progress")

    def test_inprocess_teammate_injects_claimed_task_prompt_into_next_turn(self) -> None:
        async def scenario() -> list[str]:
            with tempfile.TemporaryDirectory() as td:
                store = TaskStore(td)
                task = store.create_task("team", {"subject": "Available", "description": "Do it"})
                second_prompt_seen = asyncio.Event()

                class FakeAgent:
                    task_list_id = "team"
                    team_max_turns = 5

                    def __init__(self) -> None:
                        self.config = SimpleNamespace(project_state_dir=Path(td))
                        self.services = SimpleNamespace(task_store=TaskStore)
                        self.prompts: list[str] = []

                    async def run_turn_stream(self, prompt: str, max_steps: int = 50):
                        self.prompts.append(prompt)
                        if len(self.prompts) >= 2:
                            second_prompt_seen.set()
                        yield TurnCompleted("agent", "", "end_turn", 0)

                manager = SimpleNamespace(set_member_idle=lambda team_name, teammate_name: None, get_team=lambda team_name: None)
                agent = FakeAgent()
                with patch("bigcode.coding.teams.spawn_inprocess.POLL_SECONDS", 0.01):
                    handle = spawn_inprocess_teammate(
                        agent, "", "team", "alice", "agent-alice", FileMailbox(Path(td) / "mailbox"), "lead", manager
                    )
                    await asyncio.wait_for(second_prompt_seen.wait(), timeout=2)
                    updated = store.get_task("team", task.id)
                    self.assertEqual(updated.owner, "alice")
                    self.assertEqual(updated.status, "in_progress")
                    prompts = list(agent.prompts)
                    handle.cancel()
                    with suppress(asyncio.CancelledError):
                        await handle.task
                    return prompts

        prompts = asyncio.run(scenario())
        self.assertEqual(prompts[0], "")
        self.assertIn("Complete all open tasks.", prompts[1])
        self.assertIn("Start with task #1: Available", prompts[1])
        self.assertIn('TaskUpdate(id="1", status="completed")', prompts[1])

    def test_concurrent_inprocess_claims_assign_same_task_to_only_one_teammate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            TaskStore(td).create_task("team", {"subject": "Only one"})
            queue: multiprocessing.Queue = multiprocessing.Queue()
            processes = [
                multiprocessing.Process(target=_idle_claim_task_worker, args=(td, "alice", queue)),
                multiprocessing.Process(target=_idle_claim_task_worker, args=(td, "bob", queue)),
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(10)
                self.assertEqual(process.exitcode, 0)

            results = [queue.get(timeout=2), queue.get(timeout=2)]
            claimed = [(name, task_id) for name, task_id in results if task_id == "1"]
            self.assertEqual(len(claimed), 1)
            task = TaskStore(td).get_task("team", "1")
            self.assertEqual(task.owner, claimed[0][0])
            self.assertEqual(task.status, "in_progress")
