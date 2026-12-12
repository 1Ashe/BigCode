"""The pre-layout team transcript helpers, kept for callers that import ``bigcode.teams.transcript``."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from bigcode.coding.context.messages import (
    AssistantMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from bigcode.coding.context.transcript import Transcript
from bigcode.connections.storage.session_files import SessionFileStore


def save_transcript(
    team_dir: Path,
    agent_id: str,
    messages: list[Any],
) -> Path:
    transcript_dir = team_dir / "transcripts"
    transcript_dir.mkdir(parents=True, exist_ok=True)
    path = transcript_dir / f"{agent_id}.jsonl"
    transcript = Transcript(path, SessionFileStore())
    for message in messages:
        transcript.append(message)
    return path


def load_transcript(
    team_dir: Path,
    agent_id: str,
) -> list[Any] | None:
    path = team_dir / "transcripts" / f"{agent_id}.jsonl"
    if not path.exists():
        return None
    return Transcript(path, SessionFileStore()).load()
