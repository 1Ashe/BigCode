from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bigcode.connections.mcp import McpClientManager
from bigcode.coding.tools import ToolRegistry, ToolRunner, ToolUse, build_default_registry
from bigcode.coding.tools.base import ToolRunResult


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_questions_have_exclusive_terminal_access(self):
        runner = ToolRunner(build_default_registry())
        data = {'questions': [{'question': 'Which one?', 'options': [{'label': 'A'}, {'label': 'B'}]}]}
        tool = runner.registry.get('AskUserQuestion')
        request = tool.input_model.model_validate(data)
        self.assertTrue(tool.is_read_only(request, None))
        self.assertFalse(runner._is_concurrency_safe(ToolUse('1', tool.name, data), None))

    async def test_concurrent_results_keep_call_order(self):
        second_done = asyncio.Event()
        finished = []

        class Runner(ToolRunner):
            def _is_concurrency_safe(self, call, ctx):
                return True

            async def run_one_stream(self, call, ctx):
                if call.id == '1':
                    await asyncio.wait_for(second_done.wait(), 1)
                else:
                    second_done.set()
                finished.append(call.id)
                yield ToolRunResult(call.id, call.name)

        runner = Runner(ToolRegistry())
        ctx = SimpleNamespace(tool_registry=None, abort_event=asyncio.Event())
        calls = [ToolUse('1', 'slow', {}), ToolUse('2', 'fast', {})]
        results = [r.tool_use_id async for r in runner.run_tool_uses(calls, ctx)]
        self.assertEqual(finished, ['2', '1'])
        self.assertEqual(results, ['1', '2'])

    async def test_mcp_shutdown_continues_after_one_close_error(self):
        manager = McpClientManager({})
        close = AsyncMock()
        manager._clients.update(bad=SimpleNamespace(close=AsyncMock(side_effect=OSError('bad'))),
                                good=SimpleNamespace(close=close))
        with self.assertRaises(OSError):
            await manager.close_all()
        await manager.close_all()
        close.assert_awaited_once()
