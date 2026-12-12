from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from bigcode.coding.tasks import (
    CLAIM_ALREADY_CLAIMED,
    CLAIM_ALREADY_RESOLVED,
    CLAIM_NOT_FOUND,
    task_to_public_dict,
)
from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy
from bigcode.coding.tools.task_common import has_task_store_context, resolve_task_store


class TaskUpdateInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str | None = None
    task_id: str | None = None
    status: str | None = None
    subject: str | None = None
    description: str | None = None
    active_form: str | None = None
    owner: str | None = None
    metadata: dict[str, Any] | None = None
    blocks: list[str] | None = None
    blocked_by: list[str] | None = None
    add_blocks: list[str] | None = Field(default=None, alias="addBlocks")
    add_blocked_by: list[str] | None = Field(default=None, alias="addBlockedBy")
    deleted: bool = False

    title: str | None = None
    assignee: str | None = None


VALID_TOOL_STATUSES = {"pending", "in_progress", "completed", "deleted"}


class TaskUpdateTool(BaseTool[TaskUpdateInput, dict]):
    name = "TaskUpdate"
    description = (
        "Update a task in the current task list. Valid status flow is pending -> in_progress -> completed; "
        "use status=deleted or deleted=true only to remove irrelevant tasks. Mark work completed immediately "
        "after it is actually complete, not in a final batch. Do not mark completed while tests fail, implementation "
        "is incomplete, required files are missing, or unresolved errors remain. To start work, call "
        "TaskUpdate(id, status=\"in_progress\") and the tool will claim the task for the current agent when it has no "
        "owner. Use explicit owner only for lead assignment or reassignment. addBlocks/addBlockedBy establish "
        "dependencies. In teams, teammates should call TaskList after completing a task to find the next available item."
    )
    input_model = TaskUpdateInput
    permission_category = "state"
    state_effect = "app_state"

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return has_task_store_context(ctx)

    def is_concurrency_safe(self, input: TaskUpdateInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: TaskUpdateInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: TaskUpdateInput, ctx: ToolExecutionContext) -> ValidationResult:
        if not has_task_store_context(ctx):
            return ValidationResult(False, "Task store is not configured.")
        if not _task_id(input).strip():
            return ValidationResult(False, "id must not be empty.")
        if input.status and input.status not in VALID_TOOL_STATUSES:
            return ValidationResult(False, f"status must be one of: {', '.join(sorted(VALID_TOOL_STATUSES))}")
        return ValidationResult(True)

    async def check_permissions(self, input: TaskUpdateInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Task state update allowed.")

    async def call(self, input: TaskUpdateInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        task_id = _task_id(input)

        store, task_list_id = resolve_task_store(ctx)
        if input.deleted or input.status == "deleted":
            deleted = store.delete_task(task_list_id, task_id)
            return ToolResult(
                {
                    "task_list_id": task_list_id,
                    "task_id": task_id,
                    "deleted": deleted,
                    "updated": deleted,
                    "reason": "" if deleted else "not_found",
                    "message": f"Deleted task #{task_id}." if deleted else f"Task #{task_id} not found.",
                }
            )

        if input.status == "in_progress" and not _has_explicit_owner(input):
            claim_failure = _claim_for_in_progress(store, task_list_id, task_id, ctx)
            if claim_failure is not None:
                return claim_failure

        task = store.update_task(task_list_id, task_id, input)
        if task is None:
            return ToolResult(
                {
                    "task_list_id": task_list_id,
                    "task_id": task_id,
                    "updated": False,
                    "reason": "not_found",
                    "message": f"Task #{task_id} not found.",
                }
            )
        tasks = {item.id: item for item in store.list_tasks(task_list_id)}
        return ToolResult(
            {
                "task_list_id": task_list_id,
                "updated": True,
                "task": task_to_public_dict(task, tasks),
                "message": f"Updated task #{task.id}.",
            }
        )

def _task_id(input: TaskUpdateInput) -> str:
    return str(input.id or input.task_id or "").strip()


def _claim_for_in_progress(store: Any, task_list_id: str, task_id: str, ctx: ToolExecutionContext) -> ToolResult[dict] | None:
    current = store.get_task(task_list_id, task_id)
    if current is None:
        return _claim_failure_result(store, task_list_id, task_id, CLAIM_NOT_FOUND)

    identity = ctx.services.identity()
    if identity.team_role == "teammate" and identity.teammate_name:
        claimant = identity.teammate_name.strip()
    else:
        claimant = (identity.session_id or ctx.session_id or "default").strip() or "default"
    if current.status == "completed":
        return _claim_failure_result(store, task_list_id, task_id, CLAIM_ALREADY_RESOLVED, task=current)
    if current.owner:
        if current.owner == claimant:
            return None
        return _claim_failure_result(
            store,
            task_list_id,
            task_id,
            CLAIM_ALREADY_CLAIMED,
            task=current,
            owner=current.owner,
        )

    claimed = store.claim_task(
        task_list_id,
        task_id,
        claimant,
        check_agent_busy=identity.team_role == "teammate",
    )
    if claimed.claimed:
        return None
    return _claim_failure_result(
        store,
        task_list_id,
        task_id,
        claimed.reason,
        task=claimed.task or current,
        blocked_by=claimed.blocked_by,
        owner=claimed.owner,
    )


def _claim_failure_result(
    store: Any,
    task_list_id: str,
    task_id: str,
    reason: str,
    *,
    task: Any | None = None,
    blocked_by: list[str] | None = None,
    owner: str | None = None,
) -> ToolResult[dict]:
    tasks = {item.id: item for item in store.list_tasks(task_list_id)}
    data: dict[str, Any] = {
        "task_list_id": task_list_id,
        "task_id": task_id,
        "updated": False,
        "claimed": False,
        "reason": reason,
        "message": f"Task #{task_id} could not be claimed: {reason}.",
    }
    if task is not None:
        data["task"] = task_to_public_dict(task, tasks)
    if blocked_by:
        data["blocked_by"] = blocked_by
    if owner:
        data["owner"] = owner
    return ToolResult(data)


def _has_explicit_owner(input: TaskUpdateInput) -> bool:
    fields = getattr(input, "model_fields_set", None)
    if fields is None:
        fields = getattr(input, "__fields_set__", set())
    return bool({"owner", "assignee"} & {str(field) for field in fields or set()})
