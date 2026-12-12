from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from pydantic import BaseModel

from bigcode.bootstrap import AgentSession
from bigcode.coding import serialize_agent_event
from bigcode.connections.config import load_runtime_config
from bigcode.models.events import StreamEnd, TextDelta, ToolCallComplete, ToolCallStart
from bigcode.coding.tools import BaseTool, ToolRegistry, ToolResult
from bigcode.coding.tools.base import PermissionDecision


class EchoInput(BaseModel):
    value: str


class Echo(BaseTool):
    name = 'Echo'
    input_model = EchoInput
    permission_category = 'state'

    async def check_permissions(self, input, ctx):
        return PermissionDecision('ask', message='Echo requires approval')

    async def call(self, input, ctx, on_progress=None):
        return ToolResult({'echo': input.value})


class ScriptedClient:
    def __init__(self):
        self.requests = []

    async def stream(self, system_prompt, messages, tools):
        self.requests.append((messages, tools))
        if len(self.requests) == 1:
            yield ToolCallStart(id='call-1', name='Echo')
            yield ToolCallComplete(id='call-1', name='Echo', input={'value': 'sample'})
            yield StreamEnd('tool_use', 8, 1)
        else:
            yield TextDelta('do')
            yield TextDelta('ne')
            yield StreamEnd('end_turn', 13, 2)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        (self.home / 'models.json').write_text(json.dumps({
            'default_model': 'test:offline',
            'providers': {'test': {'base_url': 'https://test.invalid', 'api_key_env': 'TEST_API_KEY',
                                    'models': {'offline': {'id': 'fake', 'context_window': 128000}}}},
        }), encoding='utf-8')
        (self.home / 'settings.json').write_text('{"bigcode":{"mcp":{"enabled":false}}}', encoding='utf-8')
        self.enterContext(patch.dict(os.environ, {'BIGCODE_HOME': str(self.home)}))
        self.config = load_runtime_config(self.root)
        self.registry = ToolRegistry()
        self.registry.register(Echo())
        self.client = ScriptedClient()

    def session(self, **kwargs):
        session = AgentSession(self.config, registry=self.registry, model_factory=lambda model: self.client, **kwargs)
        self.addAsyncCleanup(session.shutdown)
        session.memory_manager = None
        return session

    async def test_approved_tool_second_request_and_replay(self):
        session = self.session()
        session.approval_callback = AsyncMock(return_value=True)
        await session.start()
        result = [serialize_agent_event(e) async for e in session.run_turn_stream('first')]
        self.assertTrue(all(e['schema_version'] == 1 for e in result))
        self.assertEqual([e.get('status', e['event_type']) for e in result], [
            'turn_started', 'model_request_started', 'compact_started', 'compact_completed',
            'model_tool_call_started', 'model_response_completed', 'tool_started',
            'permission_requested', 'permission_resolved', 'tool_completed',
            'model_request_started', 'compact_started', 'compact_completed', 'stream', 'stream',
            'model_response_completed', 'turn_completed', 'turn_completed',
        ])
        self.assertTrue(result[8]['approved'])
        self.assertEqual(result[-1]['assistant_text'], 'done')
        self.assertEqual(result[-1]['tool_result_count'], 1)
        session.approval_callback.assert_awaited_once()
        messages, tools = self.client.requests[1]
        self.assertEqual(tools[0]['name'], 'Echo')
        self.assertIn('call-1', str(messages))
        self.assertIn('sample', str(messages))
        journal = session.transcript.path
        before = journal.read_bytes()
        restored = self.session(session_id=session.session_id)
        self.assertTrue(journal.read_bytes().startswith(before))
        self.assertEqual([m.uuid for m in restored.messages][:len(session.messages)], [m.uuid for m in session.messages])
        self.assertEqual(len(self.client.requests), 2)

    async def test_noninteractive_deny_does_not_block(self):
        session = self.session(non_interactive=True)
        session.approval_callback = AsyncMock()
        events = [e async for e in session.run_turn_stream('deny')]
        event = next(e for e in events if e.event_type == 'permission_resolved')
        self.assertEqual((event.approved, event.source), (False, 'non_interactive'))
        session.approval_callback.assert_not_called()
        self.assertEqual(events[-1].stop_reason, 'end_turn')

    async def test_limit_without_model_request(self):
        events = [e async for e in self.session().run_turn_stream('', max_steps=0)]
        self.assertEqual(events[-1].stop_reason, 'max_steps')
        self.assertFalse(self.client.requests)
