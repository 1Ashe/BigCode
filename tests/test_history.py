from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from bigcode.coding.history import SessionHistory
from bigcode.coding.snapshot import session_snapshot_path
from bigcode.connections.storage.session_files import SessionFileStore
from bigcode.coding.context.budget import ToolBudgetState
from bigcode.coding.context.compact import ContextCompactState
from bigcode.coding.context.messages import (
    AssistantMessage,
    CompactRecordMessage,
    SystemPromptMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from bigcode.coding.context.transcript import Transcript
from bigcode.coding.plan import PlanModeState
from bigcode.coding.tools.permissions import ToolPermissionContext
from bigcode.coding.tools.read_file_state import ReadFileState


class TranscriptRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.files = SessionFileStore()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "transcripts" / "old.jsonl"

    def test_second_resume_keeps_new_conversation_after_interrupted_tool(self) -> None:
        old = Transcript(self.path, self.files)
        prefix = [UserMessage("first"), AssistantMessage([TextBlock(text="done")]), UserMessage("interrupted")]
        for message in prefix:
            old.append_message(message)
        old.append_message(AssistantMessage([ToolUseBlock(id="unfinished", name="Read")]))
        original_bytes = self.path.read_bytes()

        resumed = Transcript(self.path, self.files)
        first = resumed.replay()
        self.assertEqual(first.messages, prefix)
        self.assertEqual(first.truncated_message_count, 1)
        self.assertEqual(self.path.read_bytes(), original_bytes)
        new_turn = [
            UserMessage("next"),
            AssistantMessage([ToolUseBlock(id="new", name="Read")]),
            UserMessage([ToolResultBlock(tool_use_id="new", content="ok")], is_meta=True, origin="tool"),
            AssistantMessage([TextBlock(text="answer")]),
        ]
        for message in new_turn:
            resumed.append_message(message)
        appended_bytes = self.path.read_bytes()
        self.assertTrue(appended_bytes.startswith(original_bytes))

        second = Transcript(self.path, self.files).replay()
        self.assertEqual(second.messages, prefix + new_turn)
        self.assertEqual(second.truncated_message_count, 1)
        self.assertEqual(self.path.read_bytes(), appended_bytes)

    def test_partial_parallel_call_keeps_text_and_only_matching_pairs(self) -> None:
        history = SessionHistory(self.root, "old", self.files)
        text = TextBlock(text="progress")
        done = ToolUseBlock(id="done", name="Read")
        result = ToolResultBlock(tool_use_id="done", content="failed", is_error=True)
        assistant = AssistantMessage(
            [text, ToolUseBlock(id="lost", name="Read"), done], model="offline", usage={"tokens": 1}
        )
        results = UserMessage(
            [ToolResultBlock(tool_use_id="orphan", content="?"), result, result], is_meta=True, origin="tool"
        )
        history.append_messages([assistant, results])
        replayed = history.replay()
        self.assertEqual([m.uuid for m in replayed.messages], [assistant.uuid, results.uuid])
        restored, output = replayed.messages
        self.assertEqual(restored.content, [text, done])
        self.assertEqual((restored.model, restored.usage, restored.timestamp), ("offline", {"tokens": 1}, assistant.timestamp))
        self.assertEqual(output.content, [result])
        self.assertTrue(output.is_meta)
        self.assertEqual(output.origin, "tool")

    def test_late_result_cannot_pair_across_turns_or_steal_reused_id(self) -> None:
        history = SessionHistory(self.root, "old", self.files)
        call = ToolUseBlock(id="repeat", name="Read")
        user = UserMessage("new request")
        valid = AssistantMessage([call])
        result = UserMessage([ToolResultBlock(tool_use_id="repeat", content="current")])
        history.append_message(AssistantMessage([call]))
        self.assertEqual(history.replay().messages, [])
        history.append_messages([
            user,
            UserMessage([ToolResultBlock(tool_use_id="repeat", content="stale")]),
            valid,
            result,
            AssistantMessage([ThinkingBlock(thinking="partial")]),
        ])
        self.assertEqual(history.replay().messages, [user, valid, result])

    def test_legacy_metadata_duplicate_uuid_and_compaction(self) -> None:
        transcript = Transcript(self.path, self.files)
        transcript.append_metadata("session_started", {"model": "legacy", "cwd": "root"})
        transcript.append_metadata("loaded_skill_added", {"skill": "debug"})
        transcript.append_metadata("compact_state_set", {"turn_index": 3, "step_index": 2})
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write('{"message_class":"UserMessage","uuid":"original","timestamp":1,'
                         '"content":[{"type":"text","text":"old"}]}\n')
            stream.write('not json\n')
        transcript.append_message(UserMessage("ignored", uuid="original"))
        transcript.append_message(AssistantMessage([ToolUseBlock(id="pending", name="Read")]))
        compact = CompactRecordMessage("collapse", covered_message_ids=["original"], summary="kept", created_turn=3)
        transcript.append_message(compact)

        replayed = SessionHistory(self.root, "old", self.files).replay()
        self.assertEqual(replayed.messages, [UserMessage("old", uuid="original", timestamp=1), compact])
        self.assertEqual((replayed.bad_line_count, replayed.skipped_entry_count), (1, 1))
        self.assertEqual(replayed.state.loaded_skills, {"debug"})
        self.assertEqual((replayed.state.compact_turn_index, replayed.state.compact_step_index), (3, 2))
        item, = self.files.list(self.root)
        self.assertEqual((item.cwd, item.model, item.message_count), ("root", "legacy", 2))


class SessionHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.files = SessionFileStore()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = SimpleNamespace(
            config=SimpleNamespace(repo_root=self.root),
            effective_cwd=self.root / "cwd",
            model_ref="test:offline",
            permission_context=ToolPermissionContext(mode="plan"),
            task_list_id="tasks",
            read_file_state=ReadFileState(),
            loaded_skills={"b", "a"},
            active_skills={"a": "body"},
            last_verification={"exit_code": 0},
            compact_state=ContextCompactState(turn_index=5, step_index=3, snip_applied_turn=4, auto_compact_failures=1),
            tool_budget_state=ToolBudgetState(seen_ids={"t"}, replacements={"t": "preview"}),
            team_name="dev",
            teammate_name="member",
            team_role="teammate",
            plan_state=PlanModeState(active=True),
            system_prompt="prompt",
        )

    def test_metadata_and_v2_snapshot_share_state_but_not_schema(self) -> None:
        history = SessionHistory(self.root, "main", self.files)
        history.append_messages([], state=self.state)
        self.assertIsNone(history.load_snapshot())
        messages = [SystemPromptMessage("prompt"), UserMessage("go")]
        history.append_messages(messages, state=self.state)
        history.append_message(AssistantMessage([TextBlock(text="done")]), state=self.state)
        rows = [json.loads(line) for line in history.transcript.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r.get("message_class") for r in rows], ["SystemPromptMessage", "UserMessage", None, "AssistantMessage"])
        self.assertEqual(rows[2]["metadata_type"], "session_state_snapshot")
        payload = rows[2]["payload"]
        self.assertEqual((payload["compact_step_index"], payload["compact_snip_applied_turn"]), (3, 4))
        path = session_snapshot_path(self.root, "main")
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((snapshot["version"], snapshot["message_count"], snapshot["system_prompt"]), (2, 3, "prompt"))
        self.assertNotIn("compact_step_index", snapshot)
        self.assertNotIn("compact_snip_applied_turn", snapshot)
        self.assertNotIn("system_prompt", payload)
        for key in payload.keys() & snapshot.keys():
            self.assertEqual(payload[key], snapshot[key], key)

        self.state.compact_state.step_index = 7
        history.append_session_state_metadata(self.state)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), snapshot)
        resumed = SessionHistory(self.root, "main", self.files)
        alias = resumed.messages
        state = resumed.replay().state
        self.assertIs(resumed.messages, alias)
        self.assertEqual(alias, history.messages)
        self.assertEqual(state.compact_step_index, 7)
        self.assertEqual(state.tool_budget_replacements, {"t": "preview"})
        self.assertEqual(state.team_name, "dev")
        self.assertTrue(state.plan_state["active"])
        self.assertEqual(resumed.load_snapshot().loaded_skills, ["a", "b"])

    def test_sidechain_writes_metadata_without_creating_a_snapshot(self) -> None:
        path = self.root / "custom.jsonl"
        history = SessionHistory(self.root, "side", self.files, transcript_path=path, persist_snapshot=False)
        history.append_message(UserMessage("child"), state=self.state)
        self.assertTrue(path.is_file())
        self.assertFalse(session_snapshot_path(self.root, "side").exists())
        self.assertIsNone(history.load_snapshot())
        self.assertEqual(history.replay().state.model, "test:offline")
