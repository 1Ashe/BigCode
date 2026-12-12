from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bigcode.coding.agents.task_manager import BackgroundTask

MAX_NOTIFICATION_RESULT_LENGTH = 5000


def format_task_notification(task: BackgroundTask) -> str:
    result = task.result
    if len(result) > MAX_NOTIFICATION_RESULT_LENGTH:
        result = result[:MAX_NOTIFICATION_RESULT_LENGTH] + "\n... (truncated)"

    elapsed = ""
    if task.end_time is not None:
        secs = task.end_time - task.start_time
        if secs >= 60:
            elapsed = f"{secs / 60:.1f}m"
        else:
            elapsed = f"{secs:.1f}s"

    tokens = ""
    if task.progress.input_tokens or task.progress.output_tokens:
        tokens = (
            f"\nTokens: input={task.progress.input_tokens}, "
            f"output={task.progress.output_tokens}"
        )

    details = [f"Task ID: {task.id}"]
    if task.agent_id:
        details.append(f"Subagent ID: {task.agent_id}")
    if task.agent_type:
        details.append(f"Agent Type: {task.agent_type}")
    details.extend(
        [
            f"Agent: {task.name}",
            f"Status: {task.status}",
            f"Tool Count: {task.progress.tool_call_count}",
        ]
    )
    if task.stop_reason:
        details.append(f"Stop Reason: {task.stop_reason}")
    if task.sidechain_transcript_path:
        details.append(f"Transcript: {task.sidechain_transcript_path}")
    details.append(f"Elapsed: {elapsed}")

    return (
        f"<task-notification>\n"
        f"{chr(10).join(details)}\n"
        f"{tokens}\n"
        f"Result:\n{result}\n"
        f"</task-notification>"
    )
