from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


@dataclass
class MailboxMessage:
    id: str
    from_agent: str
    to_agent: str
    content: str
    summary: str = ""
    message_type: str = "text"
    timestamp: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MailboxMessage:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class Mailbox(Protocol):
    """Per-agent message queues of a team; the session supplies the implementation."""

    def write(self, agent_id: str, message: MailboxMessage) -> None: ...
    def read(self, agent_id: str) -> list[MailboxMessage]: ...
    def consume(self, agent_id: str) -> list[MailboxMessage]: ...
    def broadcast(self, team_members: list[str], message: MailboxMessage, exclude: str = "") -> None: ...
    def cleanup(self, agent_id: str) -> None: ...
    def cleanup_all(self) -> None: ...


def create_message(
    from_agent: str,
    to_agent: str,
    content: str,
    summary: str = "",
    message_type: str = "text",
    metadata: dict[str, Any] | None = None,
) -> MailboxMessage:
    return MailboxMessage(
        id=uuid.uuid4().hex[:12],
        from_agent=from_agent,
        to_agent=to_agent,
        content=content,
        summary=summary,
        message_type=message_type,
        timestamp=time.time(),
        metadata=metadata or {},
    )
