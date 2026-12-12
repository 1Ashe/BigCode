"""Legacy path for the task tools."""

from bigcode.coding.tools.task_create import TaskCreateInput, TaskCreateTool  # noqa: F401
from bigcode.coding.tools.task_get import TaskGetInput, TaskGetTool  # noqa: F401
from bigcode.coding.tools.task_list import TaskListInput, TaskListTool  # noqa: F401
from bigcode.coding.tools.task_update import TaskUpdateInput, TaskUpdateTool  # noqa: F401

__all__ = [
    "TaskCreateInput",
    "TaskCreateTool",
    "TaskGetInput",
    "TaskGetTool",
    "TaskListInput",
    "TaskListTool",
    "TaskUpdateInput",
    "TaskUpdateTool",
]
