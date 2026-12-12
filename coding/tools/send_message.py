from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel

from bigcode.coding.teams import AgentNameRegistry, create_message
from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy

log = logging.getLogger(__name__)


class SendMessageInput(BaseModel):
    to: str
    message: str
    summary: str = ""
    message_type: str = "text"
    metadata: dict[str, Any] | None = None


VALID_MESSAGE_TYPES = {"text", "shutdown_request", "shutdown_response"}


class SendMessageTool(BaseTool[SendMessageInput, dict]):
    name = "SendMessage"
    description = (
        "Send a message to a teammate by name or agent ID. "
        "Use to='*' to broadcast to all teammates. "
        "For text messages, include a short summary (5-10 words). "
        "Supports structured types: shutdown_request, shutdown_response."
    )
    input_model = SendMessageInput
    permission_category = "state"
    state_effect = "app_state"

    def __init__(self, team_manager, team_name, agent_id, agent_name, backend_type=None):
        super().__init__()
        self._team_manager = team_manager
        self._team_name = team_name
        self._agent_id = agent_id
        self._agent_name = agent_name
        self._backend_type = backend_type

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return self._team_manager is not None

    def is_concurrency_safe(self, input: SendMessageInput, ctx: ToolExecutionContext) -> bool:
        return False

    def is_read_only(self, input: SendMessageInput, ctx: ToolExecutionContext) -> bool:
        return False

    async def validate_input(self, input: SendMessageInput, ctx: ToolExecutionContext) -> ValidationResult:
        if self._team_manager is None:
            return ValidationResult(False, "SendMessage is only available inside an AgentTeam.")
        if not input.to.strip():
            return ValidationResult(False, "to must not be empty.")
        if not input.message.strip():
            return ValidationResult(False, "message must not be empty.")
        if input.message_type not in VALID_MESSAGE_TYPES:
            return ValidationResult(False, f"message_type must be one of: {', '.join(sorted(VALID_MESSAGE_TYPES))}")
        if input.message_type == "text" and not input.summary.strip():
            return ValidationResult(False, "Text messages require a summary.")
        return ValidationResult(True)

    async def check_permissions(self, input: SendMessageInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Team message allowed.")

    async def call(self, input: SendMessageInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        team = self._team_manager.get_team(self._team_name)
        mailbox = self._team_manager.get_mailbox(self._team_name)
        if team is None or mailbox is None:
            raise RuntimeError(f"Team '{self._team_name}' is not available.")

        from_agent_id = self._agent_id
        from_agent_name = self._agent_name or from_agent_id

        msg = create_message(
            from_agent=from_agent_name,
            to_agent=input.to,
            content=input.message,
            summary=input.summary,
            message_type=input.message_type,
            metadata=input.metadata,
        )

        registry = AgentNameRegistry.instance()

        if input.to == "*":
            member_ids = [
                m.agent_id for m in team.members
                if m.agent_id != from_agent_id
            ]
            if team.lead_agent_id != from_agent_id:
                member_ids.append(team.lead_agent_id)
            mailbox.broadcast(member_ids, msg, exclude=from_agent_id)
            self._wake_pane_members(ctx, team, member_ids)
            return ToolResult({"sent": True, "broadcast": True, "recipients": member_ids})

        target_id = _resolve_message_recipient(input.to, team, registry)
        if target_id is None:
            raise RuntimeError(f"Cannot resolve recipient '{input.to}'. Check the name or agent ID.")

        mailbox.write(target_id, msg)
        self._wake_pane(ctx, target_id)

        return ToolResult({"sent": True, "broadcast": False, "recipient": target_id})

    def _wake_pane(self, ctx: ToolExecutionContext, agent_id: str) -> None:
        pane_id = self._team_manager.get_pane_id(agent_id)
        if pane_id is None or ctx.services.panes is None:
            return
        try:
            ctx.services.panes.send_keys(pane_id, "")
        except Exception:
            pass

    def _wake_pane_members(self, ctx: ToolExecutionContext, team: Any, agent_ids: list[str]) -> None:
        for aid in agent_ids:
            self._wake_pane(ctx, aid)


def _resolve_message_recipient(to: str, team: Any, registry: AgentNameRegistry) -> str | None:
    normalized = to.strip()
    if normalized in {"lead", "team-lead", "parent"}:
        return team.lead_agent_id
    return registry.resolve(normalized)
