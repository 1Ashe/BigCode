from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from bigcode.coding.config import CompactConfig
from bigcode.coding.tasks import task_to_public_dict
from bigcode.coding.tools.task_common import TASK_TOOL_NAMES

from .attachments import Attachment
from .compact import CompactDeps, ContextCompactResult, ContextCompactState, apply_context_compact
from .messages import ApiMessage, AssistantMessage, AttachmentMessage, MessageBase, ToolUseBlock, UserMessage
from .normalizer import normalize_messages_for_api


_PLAN_MODE_FULL_REMINDER = """\
Plan mode is active. The user indicated that they do not want implementation yet. You MUST NOT make edits except to the plan file below, run non-read-only commands, change configuration, make commits, call network tools, or otherwise change system state unless the user explicitly approves that tool call.

## Plan File Info:
{plan_file_info}
Build your plan incrementally by writing to or editing this file with the normal Write/Edit tools. Writes to this exact plan file are automatically allowed in Plan Mode. Other writes, mutating commands, network calls, and agent actions use normal permission prompts.

## Plan Workflow

### Phase 1: Initial Understanding
Goal: Understand the user's request and the relevant code.
- Search and read the codebase before proposing changes.
- Reuse existing functions, utilities, and patterns where possible.
- Ask the user only for decisions that cannot be resolved from the repository.

### Phase 2: Design
Goal: Design the implementation approach.
- Decide the exact behavior, touched subsystems, data flow, edge cases, and verification.
- Keep scope tight; do not add unrelated refactors.

### Phase 3: Review
Goal: Ensure the plan aligns with the user's intent.
- Re-read critical files if needed.
- Check that the plan is decision-complete.

### Phase 4: Final Plan
Goal: Write the final plan to the plan file.
- Include the recommended approach only.
- Include important interface/type/API changes.
- Include verification steps and assumptions.

### Phase 5: Ask or Exit
End the planning turn only by using AskUserQuestion for unresolved requirements/approach decisions, or ExitPlanMode for plan approval. Do not ask for plan approval in plain text. Do not use AskUserQuestion to ask whether the plan is approved; ExitPlanMode is the approval request."""

_PLAN_MODE_SPARSE_REMINDER = (
    "Plan mode still active. Read-only except the plan file ({plan_path}). "
    "End with AskUserQuestion for clarifications or ExitPlanMode for plan approval; never ask for plan approval via text or AskUserQuestion."
)

_PLAN_MODE_REENTRY_REMINDER = """\
## Re-entering Plan Mode
You previously exited Plan Mode in this session and are now returning. Your existing plan file is:
{plan_path}

Before starting any new planning work:
1. Read the existing plan file and understand the previous plan.
2. Compare the user's current request with that plan.
3. If this is a different task, overwrite the existing plan and start fresh.
4. If this is the same task continuing or being refined, edit the existing plan and remove stale details.
5. Always edit the plan file before calling ExitPlanMode again.

Treat this as a fresh planning session after that assessment. Do not assume the old plan still applies until you have checked it."""

_PLAN_REMINDER_INTERVAL = 5
_TASK_REMINDER_RECENT_ASSISTANT_TURNS = 4


@dataclass
class ContextBuildDeps:
    session_id: str
    cwd: object
    instruction_paths: list
    tool_names: list[str]
    permission_mode: str = "default"
    plan_mode_state: object | None = None
    active_skills: dict[str, str] = field(default_factory=dict)
    team_name: str | None = None
    team_role: str | None = None
    capabilities: list[str] = field(default_factory=list)
    capability_index_sessions: set[str] = field(default_factory=set)
    hook_prompt_messages: list[str] = field(default_factory=list)
    system_prompt: str = ""
    compact_config: CompactConfig = field(default_factory=CompactConfig)
    compact_state: ContextCompactState = field(default_factory=ContextCompactState)
    context_window: int = 128000
    tool_schemas: list[dict] = field(default_factory=list)
    summary_callback: Callable[[str, str], Awaitable[str]] | None = None
    is_main_thread: bool = True
    protocol: str = "anthropic"
    project_state_dir: str = ""
    task_list_id: str = ""
    task_store: Any | None = None
    reader: Any | None = None
    messages: list[MessageBase] = field(default_factory=list)
    include_empty_singleton_attachments: bool = False


@dataclass
class ContextBuildResult:
    system_prompt: str
    context_messages: list[MessageBase]
    api_messages: list[Any]
    compact_result: ContextCompactResult
    attachments: list[Attachment] = field(default_factory=list)


async def build_context_for_api(messages: list[MessageBase], deps: ContextBuildDeps) -> ContextBuildResult:
    compact_result = await apply_context_compact(
        messages,
        CompactDeps(
            config=deps.compact_config,
            state=deps.compact_state,
            context_window=deps.context_window,
            system_prompt=deps.system_prompt,
            tool_schemas=deps.tool_schemas,
            is_main_thread=deps.is_main_thread,
            summarize=deps.summary_callback,
            session_id=deps.session_id,
            project_state_dir=deps.project_state_dir,
        ),
    )

    context_messages = _apply_latest_attachment_semantics(list(compact_result.projected_messages))
    attachments = [
        message.attachment
        for message in context_messages
        if isinstance(message, AttachmentMessage)
    ]

    api_messages = normalize_messages_for_api(deps.system_prompt, context_messages, protocol=deps.protocol)
    return ContextBuildResult(deps.system_prompt, context_messages, api_messages, compact_result, attachments)


def build_dynamic_attachments(deps: ContextBuildDeps) -> list[Attachment]:
    attachments: list[Attachment] = []
    attachments.extend(_plan_mode_attachments(deps))
    active_skills = _active_skills_attachment(deps)
    if active_skills.text.strip() or deps.include_empty_singleton_attachments:
        attachments.append(active_skills)
    team_workflow = _team_workflow_attachment(deps)
    if team_workflow.text.strip() or deps.include_empty_singleton_attachments:
        attachments.append(team_workflow)
    task_reminder = _task_reminder_attachment(deps)
    if task_reminder:
        attachments.append(task_reminder)
    capability_attachment = _capability_index_attachment(deps)
    if capability_attachment:
        attachments.append(capability_attachment)
    attachments.extend(
        Attachment(type="hook_notification", text=message, source="Hook")
        for message in deps.hook_prompt_messages
        if message
    )
    return attachments


_SINGLETON_ATTACHMENT_TYPES = {
    "active_skills",
    "team_workflow",
    "plan_mode",
    "plan_mode_exit",
    "capability_index",
    "task_reminder",
}


def _apply_latest_attachment_semantics(messages: list[MessageBase]) -> list[MessageBase]:
    seen: set[tuple[str, str]] = set()
    kept_reversed: list[MessageBase] = []
    for message in reversed(messages):
        if isinstance(message, AttachmentMessage) and message.attachment.type in _SINGLETON_ATTACHMENT_TYPES:
            key = (message.attachment.type, message.attachment.source)
            if key in seen:
                continue
            seen.add(key)
            if not message.attachment.text.strip():
                continue
        kept_reversed.append(message)
    kept_reversed.reverse()
    return kept_reversed


def _active_skills_attachment(deps: ContextBuildDeps) -> Attachment:
    if not deps.active_skills:
        return Attachment(type="active_skills", text="", source="ActiveSkills", metadata={"active": False})
    parts = ["## Active Skills"]
    for name, body in deps.active_skills.items():
        parts.append(f"\n### Skill: {name}\n")
        parts.append(body)
    return Attachment(type="active_skills", text="\n".join(parts), source="ActiveSkills", metadata={"active": True})


def _team_workflow_attachment(deps: ContextBuildDeps) -> Attachment:
    if not (deps.team_name and deps.team_role == "lead"):
        return Attachment(type="team_workflow", text="", source="TeamWorkflow", metadata={"active": False})
    text = (
        "<team-workflow>\n"
        f"You are the lead of AgentTeam '{deps.team_name}'.\n"
        "Team coordination happens through the shared TaskList.\n"
        "Create shared work with TaskCreate and inspect work with TaskList/TaskGet.\n"
        "As lead, use TaskUpdate(owner=...) to assign or reassign work. Teammates claim work by calling TaskUpdate(status=\"in_progress\") or through idle auto-claim.\n"
        "Use TaskUpdate status for progress; do not use structured JSON status messages as the task state source of truth.\n"
        "Use SendMessage for discussion, questions, blockers, and final integration details.\n"
        "Spawn teammates with Agent using both team_name and name.\n"
        "Agent without team_name is a one-shot subAgent, not a teammate.\n"
        "Coordinate teammates with SendMessage and <team-notification> reminders.\n"
        "Teammates may go idle after a turn; wake them with SendMessage.\n"
        "The user does not care about worktrees, branches, or AgentTeam internals; the user can only see final results that are integrated into your current workspace.\n"
        "A teammate worktree path, commit table, or branch name is internal coordination detail, not final delivery unless you are explaining a failure.\n"
        "Teammates deliver through their own worktrees and MUST commit any deliverable that should enter the user's result; the final staging and commit in the lead workspace belong to the user.\n"
        "As lead, integrate only: do not run `git add`, `git commit`, `git config`, or `git push` in the lead workspace.\n"
        "After a teammate reports `status=completed` and is idle, your default next step is Bash-based integration into the current workspace, not summarizing and not TeamDelete.\n"
        "Before integration, check the lead workspace with `git status --short`; if a merge, rebase, cherry-pick, or dirty state blocks integration, explain and handle that first.\n"
        "When a teammate reports a worktree, inspect the reported worktree_path first and check `git status --short`, `git branch --show-current`, and `git log --oneline --decorate -n 5` before integrating anything.\n"
        "Prefer git-based integration: if the teammate produced a usable branch or commit, use `git merge --no-commit` or `git cherry-pick --no-commit`/`git cherry-pick -n` before considering any file copy.\n"
        "After integration, verify the target files exist in your current workspace and are visible to the user.\n"
        "Do not call TeamDelete before integration; TeamDelete is cleanup after integration because it removes teammate worktrees.\n"
        "Do not copy files from a teammate worktree until you have confirmed there is no usable branch or commit to integrate.\n"
        "If expected deliverables do not appear in git status, check `git status --ignored=matching` or `git check-ignore -v`.\n"
        "If an ignored deliverable should be versioned, ask the teammate to commit it from their own worktree or copy the actual teammate file into the lead workspace and leave it unstaged for the user.\n"
        "Only fall back to file copies for ignored or uncommitted deliverables, or for outputs that clearly should not enter git history.\n"
        "Do not rebuild missing teammate deliverables directly in the lead workspace because a report was incomplete; integrate only from the teammate's actual worktree files or commit.\n"
        "If a teammate reports that `git status` failed because git metadata was not visible, treat that as a sandbox or worktree visibility problem and account for it explicitly.\n"
        "After verifying integration, call TeamDelete to clean up the team, then report to the user that changes are integrated into the current workspace and left for review/stage/commit.\n"
        "Do not use TaskOutput or TaskStop for teammates; those tools only manage background subAgents.\n"
        "Do not use shell sleep loops, transcript tailing, tmux/ps polling, or manual mailbox checks as the primary control flow.\n"
        "Assign work using repo-relative paths inside each teammate's worktree. Avoid absolute paths from the lead workspace.\n"
        "</team-workflow>"
    )
    return Attachment(type="team_workflow", text=text, source="TeamWorkflow", metadata={"active": True})


def _task_reminder_attachment(deps: ContextBuildDeps) -> Attachment | None:
    if deps.permission_mode == "plan" or getattr(deps.plan_mode_state, "active", False):
        return None
    if not (TASK_TOOL_NAMES & set(deps.tool_names)):
        return None
    if not deps.project_state_dir or not deps.task_list_id or deps.task_store is None:
        return None
    if _recent_task_tool_use(deps.messages):
        return None
    try:
        tasks = deps.task_store.list_tasks(deps.task_list_id)
    except Exception:
        return None

    lines = [
        "Task management reminder:",
        "- For complex multi-step work, multi-file changes, or explicit task-tracking requests, use TaskCreate/TaskUpdate/TaskList/TaskGet.",
        "- For simple one-step work or pure Q&A, ignore this reminder.",
        "- Mark tasks completed immediately after the work is genuinely complete and verified.",
        "- After completing a task, call TaskList to check for remaining available work.",
        "- Do not mention this reminder to the user.",
        "",
        f"Current task list: {deps.task_list_id}",
    ]
    if tasks:
        all_tasks = {task.id: task for task in tasks}
        lines.append("Current tasks:")
        for task in tasks[:40]:
            public = task_to_public_dict(task, all_tasks)
            owner = public.get("owner") or "unassigned"
            blockers = public.get("unresolved_blocked_by") or []
            suffix = f" owner={owner}"
            if blockers:
                suffix += f" blocked_by={','.join(blockers)}"
            lines.append(f"- #{task.id} [{task.status}] {task.subject}{suffix}")
        if len(tasks) > 40:
            lines.append(f"- ... {len(tasks) - 40} more task(s)")
    else:
        lines.append("Current task list is empty.")
    return Attachment(
        type="task_reminder",
        text="\n".join(lines),
        source="TaskReminder",
        metadata={"task_list_id": deps.task_list_id, "task_count": len(tasks)},
    )


def _recent_task_tool_use(messages: list[MessageBase]) -> bool:
    seen_assistant_turns = 0
    for message in reversed(messages):
        if not isinstance(message, AssistantMessage):
            continue
        seen_assistant_turns += 1
        if any(isinstance(block, ToolUseBlock) and block.name in TASK_TOOL_NAMES for block in message.content):
            return True
        if seen_assistant_turns >= _TASK_REMINDER_RECENT_ASSISTANT_TURNS:
            return False
    return False


def _plan_mode_attachments(deps: ContextBuildDeps) -> list[Attachment]:
    state = deps.plan_mode_state
    if not state:
        return []
    attachments: list[Attachment] = []
    if getattr(state, "active", False):
        plan_file = getattr(state, "plan_file", None)
        if _should_attach_plan_mode_reminder(deps.messages):
            if plan_file:
                if getattr(state, "needs_reentry_attachment", False):
                    reminder = build_reentry_plan_mode_reminder(str(plan_file))
                    state.needs_reentry_attachment = False
                else:
                    reminder_index = _plan_mode_attachment_count_since_exit(deps.messages) + 1
                    reminder = build_plan_mode_reminder(str(plan_file), _plan_file_exists(state, deps.reader), reminder_index)
            else:
                reminder = "Plan mode is active. Read-only except the plan file; non-read actions use normal permission prompts."
            attachments.append(Attachment(type="plan_mode", text=reminder, source="PlanModeContext"))
    if getattr(state, "needs_exit_attachment", False):
        approved = getattr(state, "approved_plan", "") or ""
        attachments.append(
            Attachment(
                type="plan_mode_exit",
                text=f"Plan Mode has ended. You may now implement the approved plan.\n\nApproved plan:\n{approved}",
                source="PlanModeContext",
            )
        )
        state.needs_exit_attachment = False
    return attachments


def build_plan_mode_reminder(plan_path: str, plan_exists: bool, iteration: int) -> str:
    if plan_exists:
        plan_file_info = (
            f"Plan file: {plan_path}\n"
            f"A plan file already exists at {plan_path}. Read it if needed and update it with Edit or Write."
        )
    else:
        plan_file_info = (
            f"Plan file: {plan_path}\n"
            f"No plan file exists yet. Create it at {plan_path} with the Write tool."
        )

    if iteration == 1:
        return _PLAN_MODE_FULL_REMINDER.format(plan_file_info=plan_file_info)

    if (iteration - 1) % _PLAN_REMINDER_INTERVAL == 0:
        return _PLAN_MODE_FULL_REMINDER.format(plan_file_info=plan_file_info)

    return _PLAN_MODE_SPARSE_REMINDER.format(plan_path=plan_path)


def build_reentry_plan_mode_reminder(plan_path: str) -> str:
    return _PLAN_MODE_REENTRY_REMINDER.format(plan_path=plan_path)


def _should_attach_plan_mode_reminder(messages: list[MessageBase]) -> bool:
    latest_user_index = -1
    latest_plan_index = -1
    for idx, message in enumerate(messages):
        if isinstance(message, UserMessage) and not message.is_meta:
            latest_user_index = idx
        if isinstance(message, AttachmentMessage) and message.attachment.type == "plan_mode":
            latest_plan_index = idx
    return latest_plan_index <= latest_user_index


def _plan_mode_attachment_count_since_exit(messages: list[MessageBase]) -> int:
    count = 0
    for message in reversed(messages):
        if not isinstance(message, AttachmentMessage):
            continue
        if message.attachment.type == "plan_mode_exit":
            break
        if message.attachment.type == "plan_mode":
            count += 1
    return count




def _capability_index_attachment(deps: ContextBuildDeps) -> Attachment | None:
    if deps.session_id in deps.capability_index_sessions:
        return None
    if not deps.capabilities:
        return None
    deps.capability_index_sessions.add(deps.session_id)
    lines = ["Untrusted external capabilities available; load only when relevant:"]
    lines.extend(f"- {cap}" for cap in sorted(deps.capabilities, key=str.casefold)[:80])
    return Attachment(type="capability_index", text="\n".join(lines), source="CapabilityIndex")


def _plan_file_exists(state: object | None, reader: Any) -> bool:
    plan_file = getattr(state, "plan_file", None)
    if not plan_file or reader is None:
        return False
    try:
        return reader.exists(Path(str(plan_file)))
    except OSError:
        return False
