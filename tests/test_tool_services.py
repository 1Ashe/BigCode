from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bigcode.bootstrap import AgentSession
from bigcode.connections.config import load_runtime_config
from bigcode.coding.agents import AgentDef
from bigcode.coding.teams import AgentNameRegistry, BackendType
from bigcode.coding.tools.agent_tool import AgentTool, AgentToolInput
from bigcode.coding.tools.enter_worktree import EnterWorktreeInput, EnterWorktreeTool
from bigcode.coding.tools.exit_worktree import ExitWorktreeInput, ExitWorktreeTool
from bigcode.coding.tools.permissions.models import PermissionTarget
from bigcode.coding.tools.permissions.safety import check_team_lead_git_boundary
from bigcode.coding.tools.task_create import TaskCreateInput, TaskCreateTool
from bigcode.coding.tools.team_create import TeamCreateInput, TeamCreateTool
from bigcode.coding.tools.team_delete import TeamDeleteInput, TeamDeleteTool
from bigcode.coding.teams.spawn_inprocess import InProcessTeammateHandle
from bigcode.connections.git import Worktree


class ToolServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.original = root / 'project'
        self.worktree = root / 'isolated'
        self.original.mkdir()
        self.worktree.mkdir()
        self.enterContext(patch.dict(os.environ, {'BIGCODE_HOME': str(root / 'home')}))
        config = replace(load_runtime_config(self.original), workspace_roots=[self.original, root / 'extra'])
        self.session = AgentSession(config, non_interactive=True, is_main_thread=False, persist_snapshot=False)
        self.addAsyncCleanup(self.session.shutdown)
        self.manager = self.session.worktree_manager
        wt = Worktree('sample', str(self.worktree), 'worktree-sample', 'HEAD', 'base')
        self.manager.active[wt.name] = wt
        self.manager.create = AsyncMock(return_value=wt)
        self.manager._get_current_branch = lambda: 'main'
        self.manager._get_head_commit = lambda: 'base'
        self.manager._remove_worktree = AsyncMock()
        self.ctx = self.session.make_tool_context()
        self.original_roots = list(self.ctx.workspace_roots)

    async def test_team_identity_and_permissions_change_in_the_same_context(self):
        target = PermissionTarget('Bash', 'bash', command='git commit -m test')
        self.assertIsNone(check_team_lead_git_boundary(target, self.ctx))
        created = await TeamCreateTool().call(TeamCreateInput(team_name='Test Group'), self.ctx)
        self.assertEqual(created.data['team_name'], 'test-group')
        self.assertEqual(check_team_lead_git_boundary(target, self.ctx).behavior, 'deny')
        task = await TaskCreateTool().call(TaskCreateInput(subject='test'), self.ctx)
        self.assertEqual(task.data['task_list_id'], 'test-group')
        await TeamDeleteTool().call(TeamDeleteInput(team_name='test-group'), self.ctx)
        self.assertIsNone(check_team_lead_git_boundary(target, self.ctx))

    async def test_teammate_uses_parent_factory_and_isolated_context(self):
        self.enterContext(patch.object(self.session.team_manager, 'detect_backend', return_value=BackendType.IN_PROCESS))
        await TeamCreateTool().call(TeamCreateInput(team_name='sample'), self.ctx)
        self.addCleanup(AgentNameRegistry.instance().unregister, 'writer')
        request = AgentToolInput(prompt='Draft text', description='Draft', team_name='sample', name='writer')
        # The launch service registers the returned handle, and shutdown awaits its task,
        # so the stub has to carry a real task rather than an AsyncMock.
        idle = asyncio.create_task(asyncio.sleep(60))
        self.addAsyncCleanup(idle.cancel)

        def spawn_teammate(agent, **kwargs):
            return InProcessTeammateHandle(agent, idle, name='writer', agent_id=agent.session_id, team_name='sample')

        with patch.object(self.session, 'create_child', wraps=self.session.create_child) as factory, \
                patch('bigcode.coding.teams.spawn_inprocess.spawn_inprocess_teammate', side_effect=spawn_teammate) as spawn:
            result = await AgentTool().call(request, self.ctx)
        factory.assert_called_once()
        child = spawn.call_args.kwargs['agent']
        self.addAsyncCleanup(child.shutdown)
        self.assertEqual(child.team_role, 'teammate')
        self.assertEqual(child.task_list_id, 'sample')
        self.assertEqual(child.effective_workspace_roots, [self.worktree])
        self.assertEqual(child.permission_context.mode, 'auto')
        self.assertEqual(child.session_id, result.data['agent_id'])
        self.assertIn('[TEAMMATE RUNTIME]', spawn.call_args.kwargs['prompt'])
        self.assertTrue(spawn.call_args.kwargs['prompt'].endswith(request.prompt))
        self.assertEqual(self.session.effective_cwd, self.original)

    async def test_plan_foreground_and_isolated_background_launch(self):
        definition = AgentDef('reader', 'read only', permission_mode='plan')
        self.enterContext(patch.object(self.session.agent_loader, 'get', return_value=definition))
        request = AgentToolInput(prompt='Inspect', description='Inspect files', subagent_type='reader')
        tool = AgentTool()
        self.assertTrue(tool.is_read_only(request, self.ctx))
        completed = dict(agent_id='id', agent_type='reader', content='done', stop_reason='end_turn',
                         total_tool_use_count=2, total_duration_ms=90, total_tokens=13)
        with patch.object(self.session, 'run_subagent', return_value=completed) as run:
            result = await tool.call(request, self.ctx)
        run.assert_awaited_once_with(definition, request.prompt, model_ref=None)
        self.assertEqual(result.data['result'], 'done')
        request.run_in_background = True
        request.isolation = 'worktree'
        self.assertFalse(tool.is_read_only(request, self.ctx))
        with patch.object(self.session, 'start_background_subagent', return_value={'agent_id': 'task'}) as background:
            result = await tool.call(request, self.ctx)
        self.assertEqual(result.data['status'], 'async_launched')
        self.assertEqual(background.await_args.args[0].isolation, 'worktree')
        self.assertEqual(definition.isolation, '')

    def assert_workspace(self, cwd, roots):
        self.assertEqual(self.session.effective_cwd, cwd)
        self.assertEqual(self.session.effective_workspace_roots, roots)
        fresh = self.session.make_tool_context()
        self.assertEqual(self.ctx.cwd, cwd)
        self.assertEqual(self.ctx.cwd, fresh.cwd)
        self.assertEqual(self.ctx.workspace_roots, fresh.workspace_roots)
        self.assertEqual(self.ctx.sandbox_config, fresh.sandbox_config)

    async def test_enter_then_keep_updates_current_and_future_tool_contexts(self):
        entered = await EnterWorktreeTool().call(EnterWorktreeInput(name='sample'), self.ctx)
        self.assertEqual(entered.data['branch'], 'worktree-sample')
        self.assert_workspace(self.worktree, [self.worktree])
        self.assertNotIn(self.original, self.ctx.workspace_roots)
        self.assertIn(self.session.config.project_state_dir, self.ctx.workspace_roots)
        self.assertEqual(self.manager.get_current_session().original_cwd, str(self.original))
        kept = await ExitWorktreeTool().call(ExitWorktreeInput(action='keep'), self.ctx)
        self.assertTrue(kept.data['preserved'])
        self.assert_workspace(self.original, self.session.base_workspace_roots)
        self.assertEqual(self.ctx.workspace_roots, self.original_roots)
        self.manager._remove_worktree.assert_not_awaited()

    async def test_remove_requires_discard_and_only_restores_roots_on_success(self):
        await self.manager.enter('sample', original_cwd=self.original)
        self.session.set_effective_cwd(self.worktree, include_workspace_root=True)
        self.ctx = self.session.make_tool_context()
        changes = [SimpleNamespace(returncode=0, stdout=' M file\n'), SimpleNamespace(returncode=0, stdout='2')]
        with patch('bigcode.connections.git.changes._run_git', side_effect=changes):
            with self.assertRaisesRegex(RuntimeError, '1 uncommitted file and 2 commits.*discard_changes: true'):
                await ExitWorktreeTool().call(ExitWorktreeInput(action='remove'), self.ctx)
        self.assert_workspace(self.worktree, [self.worktree])
        self.assertIsNotNone(self.manager.get_current_session())
        self.manager._remove_worktree.assert_not_awaited()
        removed = await ExitWorktreeTool().call(ExitWorktreeInput(action='remove', discard_changes=True), self.ctx)
        self.assertTrue(removed.data['removed'])
        self.manager._remove_worktree.assert_awaited_once()
        self.assert_workspace(self.original, self.session.base_workspace_roots)
        self.assertEqual(self.ctx.workspace_roots, self.original_roots)
