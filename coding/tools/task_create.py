from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from bigcode.coding.tasks import task_to_public_dict
from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy
from bigcode.coding.tools.task_common import has_task_store_context, resolve_task_store


class TaskCreateInput(BaseModel):
    subject: str | None = None
    description: str = ""
    active_form: str = ""
    owner: str | None = None
    metadata: dict[str, Any] | None = None
    blocks: list[str] | None = None
    blocked_by: list[str] | None = None

    title: str | None = None
    assignee: str | None = None


class TaskCreateTool(BaseTool[TaskCreateInput, dict]):
    name = "TaskCreate"
    description = (
        "Create a task in the current task list. Use this for complex work with three or more steps, "
        "multi-file changes, multiple requirements, Plan Mode follow-through, explicit user requests to track work, "
        "or team coordination. Do not use it for single-step commands, simple Q&A, or trivial edits. "
        "Fields: subject is the concise task name; description is the full context and acceptance detail; "
        "active_form is the present-tense form shown while work is in progress; metadata stores structured extra context. "
        "New tasks default to status=pending and no owner unless owner is provided. In a team, all teammates share this "
        "task list and tasks may be assigned by owner."
    )
    input_model = TaskCreateInput
    permission_category = "state"
    state_effect = "app_state"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return has_task_store_context(ctx)

    def is_concurrency_safe(self, input: TaskCreateInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: TaskCreateInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: TaskCreateInput, ctx: ToolExecutionContext) -> ValidationResult:
        if not has_task_store_context(ctx):
            return ValidationResult(False, "Task store is not configured.")
        if not _subject(input).strip():
            return ValidationResult(False, "subject must not be empty.")
        return ValidationResult(True)

    async def check_permissions(self, input: TaskCreateInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Task state update allowed.")

    async def call(self, input: TaskCreateInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:

        store, task_list_id = resolve_task_store(ctx)
        task = store.create_task(task_list_id, input)
        return ToolResult(
            {
                "task_list_id": task_list_id,
                "task": task_to_public_dict(task),
                "message": f"Created task #{task.id}: {task.subject}",
            }
        )

def _subject(input: TaskCreateInput) -> str:
    return (input.subject or input.title or "").strip()
