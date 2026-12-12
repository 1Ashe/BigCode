from __future__ import annotations

from bigcode.coding.tasks import TaskStorage
from bigcode.coding.tools.base import ToolExecutionContext


TASK_TOOL_NAMES = {"TaskCreate", "TaskGet", "TaskList", "TaskUpdate"}


def resolve_task_store(ctx: ToolExecutionContext) -> tuple[TaskStorage, str]:
    if ctx.project_state_dir is None:
        raise RuntimeError("Project state directory is not available.")
    if ctx.services.open_tasks is None:
        raise RuntimeError("Task storage is not available.")
    task_list_id = ctx.services.identity().task_list_id or ctx.session_id or "default"
    return ctx.services.open_tasks(ctx.project_state_dir), task_list_id


def has_task_store_context(ctx: ToolExecutionContext) -> bool:
    return ctx.project_state_dir is not None and ctx.services.open_tasks is not None
