from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from bigcode.engine.events import ToolCompleted, TurnCompleted
from bigcode.coding.context.messages import UserMessage
from bigcode.coding.tasks import CLAIM_CLAIMED, Task, get_task_list_id
from bigcode.coding.tasks import unresolved_blockers

from bigcode.coding.teams.mailbox import Mailbox, MailboxMessage
from bigcode.coding.teams.progress import TeammateProgress, random_verb

if TYPE_CHECKING:
    from bigcode.coding.session import AgentSession

log = logging.getLogger(__name__)

POLL_SECONDS = 0.5


class InProcessTeammateHandle:
    def __init__(
        self,
        agent: AgentSession,
        task: asyncio.Task[str],
        name: str,
        agent_id: str = "",
        team_name: str = "",
        progress: TeammateProgress | None = None,
    ) -> None:
        self.agent = agent
        self.task = task
        self.name = name
        self.agent_id = agent_id
        self.team_name = team_name
        self.progress = progress

    @property
    def done(self) -> bool:
        return self.task.done()

    @property
    def result(self) -> str | None:
        if self.task.done():
            try:
                return self.task.result()
            except (asyncio.CancelledError, Exception):
                return None
        return None

    def cancel(self) -> None:
        if not self.task.done():
            self.task.cancel()


def _message_reminder(messages: list[MailboxMessage]) -> str:
    lines = ["<team-mailbox>"]
    for message in messages:
        lines.append(
            f'from={message.from_agent} type={message.message_type} summary="{message.summary}": {message.content}'
        )
    lines.append("</team-mailbox>")
    return "\n".join(lines)


def _task_assignment_prompt(task: Task) -> str:
    parts = [
        f'<task-assignment task_id="{task.id}">',
        "Complete all open tasks.",
        f"Start with task #{task.id}: {task.subject}",
    ]
    if task.description:
        parts.extend(["", "Description:", task.description])
    if task.active_form:
        parts.extend(["", f"Active form: {task.active_form}"])
    if task.blocks:
        parts.append(f"Blocks: {', '.join(task.blocks)}")
    if task.blocked_by:
        parts.append(f"Blocked by: {', '.join(task.blocked_by)}")
    parts.extend(
        [
            "",
            f"Work on task #{task.id} now. When the work is complete and verified, call "
            f'TaskUpdate(id="{task.id}", status="completed"), then call TaskList to find the next available task.',
            "</task-assignment>",
        ]
    )
    return "\n".join(parts)


def _set_member_active(manager: Any, team_name: str, teammate_name: str, active: bool) -> None:
    try:
        team = manager.get_team(team_name)
        if team is None:
            return
        manager.set_member_active(team_name, teammate_name, active)
    except Exception:
        return


def _claim_next_available_task(agent: AgentSession, teammate_name: str) -> Task | None:
    project_state_dir = getattr(getattr(agent, "config", None), "project_state_dir", None)
    if project_state_dir is None:
        return None
    task_list_id = get_task_list_id(agent)
    store = agent.services.task_store(project_state_dir)
    tasks = store.list_tasks(task_list_id)
    by_id = {task.id: task for task in tasks}
    for task in tasks:
        if task.status != "pending" or task.owner or unresolved_blockers(task, by_id):
            continue
        claimed = store.claim_task(task_list_id, task.id, teammate_name, check_agent_busy=True)
        if not claimed.claimed or claimed.reason != CLAIM_CLAIMED or claimed.task is None:
            continue
        store.update_task(task_list_id, task.id, {"status": "in_progress"})
        return store.get_task(task_list_id, task.id) or claimed.task
    return None


def spawn_inprocess_teammate(
    agent: AgentSession,
    prompt: str,
    team_name: str,
    teammate_name: str,
    agent_id: str,
    mailbox: Mailbox,
    lead_agent_id: str,
    manager: Any,
) -> InProcessTeammateHandle:
    progress = TeammateProgress(name=teammate_name, team_name=team_name, spinner_verb=random_verb())

    def on_progress(event: Any) -> None:
        if isinstance(event, ToolCompleted):
            progress.record_tool_use(event.tool_name, {})

    async def _run() -> str:
        next_prompt = prompt
        assistant_text = ""
        try:
            while True:
                pending = mailbox.consume(agent_id)
                if pending:
                    reminder = UserMessage(_message_reminder(pending), is_meta=True, origin="team-mailbox")
                    if hasattr(agent, "append_message"):
                        agent.append_message(reminder)
                    else:
                        agent.messages.append(reminder)
                        agent.transcript.append(reminder)
                    if next_prompt.strip():
                        next_prompt = f"{next_prompt}\n\n{pending[-1].content}"
                    else:
                        next_prompt = pending[-1].content
                async for event in agent.run_turn_stream(next_prompt, max_steps=getattr(agent, "team_max_turns", 50)):
                    on_progress(event)
                    if isinstance(event, TurnCompleted):
                        assistant_text = event.assistant_text
                manager.set_member_idle(team_name, teammate_name)
                while True:
                    await asyncio.sleep(POLL_SECONDS)
                    queued = mailbox.consume(agent_id)
                    if not queued:
                        claimed_task = _claim_next_available_task(agent, teammate_name)
                        if claimed_task is None:
                            continue
                        _set_member_active(manager, team_name, teammate_name, True)
                        next_prompt = _task_assignment_prompt(claimed_task)
                        break
                    _set_member_active(manager, team_name, teammate_name, True)
                    if not queued:
                        continue
                    shutdown = next((item for item in queued if item.message_type == "shutdown_request"), None)
                    if shutdown is not None:
                        progress.status = "completed"
                        _set_member_active(manager, team_name, teammate_name, False)
                        return assistant_text
                    reminder = UserMessage(_message_reminder(queued), is_meta=True, origin="team-mailbox")
                    if hasattr(agent, "append_message"):
                        agent.append_message(reminder)
                    else:
                        agent.messages.append(reminder)
                        agent.transcript.append(reminder)
                    next_prompt = queued[-1].content
                    break
        except asyncio.CancelledError:
            progress.status = "stopped"
            log.info("Teammate %s cancelled", teammate_name)
            raise
        except Exception as exc:
            progress.status = "failed"
            log.error("Teammate %s failed: %s", teammate_name, exc, exc_info=True)
            raise
        finally:
            try:
                agent.services.task_store(agent.config.project_state_dir).unassign_owner_tasks(
                    get_task_list_id(agent),
                    [teammate_name],
                    "teammate stopped",
                )
            except Exception:
                pass

    task = asyncio.create_task(_run(), name=f"teammate-{team_name}-{teammate_name}")
    return InProcessTeammateHandle(
        agent=agent,
        task=task,
        name=teammate_name,
        agent_id=agent_id,
        team_name=team_name,
        progress=progress,
    )
