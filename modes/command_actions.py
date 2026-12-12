from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

from bigcode.coding.context.compact import CompactDeps, ContextCompactResult, apply_context_compact
from bigcode.coding.tools.base import EmptyInput
from bigcode.coding.tools.permissions import PermissionMode
from bigcode.coding.tools.plan.EnterPlanMode import EnterPlanModeTool
from bigcode.coding.worktree import Worktree, WorktreeSession


PERMISSION_MODES = frozenset(get_args(PermissionMode))


@dataclass(frozen=True)
class PlanInfo:
    path: str
    entered: bool
    content: str = ""


async def prepare_plan(session: Any, *, read_content: bool = True) -> PlanInfo:
    if not session.plan_state.active:
        await EnterPlanModeTool().call(EmptyInput(), session.make_tool_context())
        return PlanInfo(path=session.plan_state.plan_file, entered=True)
    path = session.plan_state.plan_file or str(session.plan_store.get_path(session.session_id))
    content = session.plan_store.read(session.session_id) if read_content else None
    return PlanInfo(path=path, entered=False, content=content or "")


async def compact_context(session: Any) -> ContextCompactResult:
    compacted = await apply_context_compact(
        session.messages,
        CompactDeps(
            config=session.config.compact,
            state=session.compact_state,
            context_window=session.model.context_window or 128000,
            system_prompt=session.system_prompt,
            tool_schemas=session.registry.schemas_for_model(),
            is_main_thread=session.is_main_thread,
            summarize=session._summarize_context,
        ),
        force_auto=True,
    )
    session._append_compact_records(compacted.records_to_append)
    session.read_file_state.clear()
    session._save_snapshot()
    return compacted


def set_permission_mode(session: Any, mode: str) -> str:
    if mode not in PERMISSION_MODES:
        raise ValueError(mode)
    previous = session.permission_context.mode
    session.permission_context.mode = mode
    session._save_snapshot()
    return previous


async def discover_mcp(session: Any) -> None:
    await session.mcp_manager.discover()


async def invoke_skill(session: Any, name: str, args: str) -> dict[str, Any]:
    return await session.invoke_skill(name, args)


def clear_active_skills(session: Any) -> None:
    if hasattr(session, "clear_active_skills"):
        session.clear_active_skills()


def reload_skills(session: Any) -> int:
    if hasattr(session, "unregister_all_skill_directory_tools"):
        session.unregister_all_skill_directory_tools()
    if hasattr(session, "refresh_skill_registry"):
        session.refresh_skill_registry()
    return len(session.skill_registry.list())


async def create_worktree(session: Any, name: str, base: str) -> Worktree:
    worktree = await session.worktree_manager.create(name, base)
    await enter_worktree(session, name)
    return worktree


async def enter_worktree(session: Any, name: str) -> WorktreeSession:
    current = await session.worktree_manager.enter(
        name, original_cwd=session.effective_cwd, session_id=session.session_id,
    )
    session.set_effective_cwd(Path(current.worktree_path), include_workspace_root=True)
    return current


async def exit_worktree(session: Any, *, remove: bool, discard: bool) -> WorktreeSession | None:
    manager = session.worktree_manager
    current = manager.get_current_session()
    if current is None:
        return None
    await manager.exit(current.worktree_name, action="remove" if remove else "keep", discard_changes=discard)
    session.set_effective_cwd(Path(current.original_cwd), include_workspace_root=False)
    return current
