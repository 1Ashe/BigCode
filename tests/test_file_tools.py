"""The built-in file tools against a real temporary workspace, through their file operations.

Each tool runs through ToolRunner, so validation, permission checks and the read-state
tracking take part, not only the tool's own call.
"""
from __future__ import annotations

import asyncio
import tempfile
import threading
import unittest
from pathlib import Path

from bigcode.coding.tools import ToolExecutionContext, ToolRegistry, ToolRunner, ToolUse
from bigcode.coding.tools.edit.Edit import EditTool
from bigcode.coding.tools.glob.Glob import GlobTool
from bigcode.coding.tools.grep.Grep import GrepTool
from bigcode.coding.tools.permissions import ToolPermissionContext
from bigcode.coding.tools.read.Read import ReadTool
from bigcode.coding.tools.read_file_state import ReadFileState
from bigcode.coding.tools.write.Write import WriteTool
from bigcode.connections.fs import LocalFileOperations


class FileToolTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "work").mkdir()
        self.work = self.root / "work"
        self.ctx = ToolExecutionContext(
            cwd=self.work,
            workspace_roots=[self.work],
            permission_context=ToolPermissionContext(mode="auto"),
            read_file_state=ReadFileState(),
            abort_event=threading.Event(),
            session_id="session",
            fs=LocalFileOperations(),
        )
        self.registry = ToolRegistry()
        for tool in (ReadTool(), WriteTool(), EditTool(), GlobTool(), GrepTool()):
            self.registry.register(tool)
        self.runner = ToolRunner(self.registry)

    def run_tool(self, name: str, **data):
        return asyncio.run(self.runner.run_one(ToolUse("call", name, data), self.ctx))

    def data(self, result):
        self.assertFalse(result.is_error, result.error_message)
        return result.output.data

    def test_write_read_edit_round_trip(self) -> None:
        self.data(self.run_tool("Write", file_path="src/app.py", content="print('a')\nprint('b')\n"))
        self.assertEqual((self.work / "src/app.py").read_text(encoding="utf-8"), "print('a')\nprint('b')\n")

        read = self.data(self.run_tool("Read", file_path="src/app.py"))
        self.assertEqual(read["content"], "1: print('a')\n2: print('b')")
        self.assertEqual(read["line_count"], 2)

        edited = self.data(self.run_tool("Edit", file_path="src/app.py", old_string="print('b')", new_string="print('c')"))
        self.assertEqual(edited["replacements"], 1)
        self.assertEqual((self.work / "src/app.py").read_text(encoding="utf-8"), "print('a')\nprint('c')\n")

    def test_edit_is_refused_after_an_external_change(self) -> None:
        self.data(self.run_tool("Write", file_path="app.py", content="original\n"))
        self.data(self.run_tool("Read", file_path="app.py"))
        (self.work / "app.py").write_text("changed elsewhere\n", encoding="utf-8")

        result = self.run_tool("Edit", file_path="app.py", old_string="original", new_string="edited")

        self.assertTrue(result.is_error)
        self.assertIn("File changed on disk since it was read.", result.error_message)
        self.assertEqual((self.work / "app.py").read_text(encoding="utf-8"), "changed elsewhere\n")

    def test_reading_an_unchanged_range_twice_reports_the_repeat(self) -> None:
        self.data(self.run_tool("Write", file_path="app.py", content="one\ntwo\nthree\n"))
        self.assertEqual(self.data(self.run_tool("Read", file_path="app.py", offset=0, limit=2))["type"], "text")
        repeat = self.data(self.run_tool("Read", file_path="app.py", offset=0, limit=2))
        self.assertEqual(repeat["type"], "file_unchanged")
        refused = self.run_tool("Edit", file_path="app.py", old_string="two", new_string="TWO")
        self.assertIn("File must be fully read before editing.", refused.error_message)
        self.data(self.run_tool("Read", file_path="app.py"))
        self.data(self.run_tool("Edit", file_path="app.py", old_string="two", new_string="TWO"))
        self.assertEqual(self.data(self.run_tool("Read", file_path="app.py", offset=0, limit=2))["type"], "text")

    def test_glob_and_grep(self) -> None:
        self.data(self.run_tool("Write", file_path="notes/first.txt", content="a needle\nplain\n"))
        self.data(self.run_tool("Write", file_path="notes/second.txt", content="nothing here\n"))
        self.data(self.run_tool("Write", file_path="top.md", content="needle at the top\n"))

        found = self.data(self.run_tool("Glob", pattern="**/*.txt"))
        # Matches are reported with the platform's own separators.
        self.assertEqual(found["matches"], sorted([str(Path("notes") / "first.txt"), str(Path("notes") / "second.txt")]))
        self.assertEqual((found["count"], found["truncated"]), (2, False))

        hits = self.data(self.run_tool("Grep", pattern="needle", glob="*.txt"))["matches"]
        self.assertEqual([(Path(hit["file"]).relative_to(self.work).as_posix(), hit["line"]) for hit in hits], [("notes/first.txt", 1)])
        single = self.data(self.run_tool("Grep", pattern="nothing", path="notes/second.txt"))["matches"]
        self.assertEqual([hit["text"] for hit in single], ["nothing here"])

    def test_targets_outside_the_workspace_and_missing_files_are_tool_errors(self) -> None:
        outside = self.run_tool("Write", file_path=str(self.root / "outside.txt"), content="x")
        self.assertTrue(outside.is_error)
        self.assertIn("Write target is outside workspace.", outside.error_message)
        self.assertFalse((self.root / "outside.txt").exists())

        missing = self.run_tool("Read", file_path="missing.txt")
        self.assertTrue(missing.is_error)
        self.assertIn("missing.txt", missing.error_message)

        (self.work / "notes").mkdir()
        folder = self.run_tool("Read", file_path="notes")
        self.assertTrue(folder.is_error)
        self.assertIn("Read only supports regular files.", folder.error_message)

    def test_write_creates_missing_parent_directories(self) -> None:
        # Resolving the parent used to require it to exist, so this failed with a system error.
        self.data(self.run_tool("Write", file_path="pkg/new/module.py", content="VALUE = 1\n"))
        self.assertEqual((self.work / "pkg/new/module.py").read_text(encoding="utf-8"), "VALUE = 1\n")
        self.assertEqual(self.data(self.run_tool("Glob", pattern="pkg/**/*.py"))["matches"], [str(Path("pkg") / "new" / "module.py")])

    def test_ambiguous_edit_needs_replace_all(self) -> None:
        self.data(self.run_tool("Write", file_path="app.py", content="x\nx\n"))
        result = self.run_tool("Edit", file_path="app.py", old_string="x", new_string="y")
        self.assertTrue(result.is_error)
        self.assertIn("old_string appears multiple times; set replace_all=true.", result.error_message)
        self.assertEqual(self.data(self.run_tool("Edit", file_path="app.py", old_string="x", new_string="y", replace_all=True))["replacements"], 2)
        self.assertEqual((self.work / "app.py").read_text(encoding="utf-8"), "y\ny\n")


if __name__ == "__main__":
    unittest.main()
