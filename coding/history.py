from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from bigcode.coding.context.messages import MessageBase
from bigcode.coding.context.transcript import Transcript, TranscriptReplayResult

from .ports import SessionFiles
from .snapshot import SessionSnapshot

if TYPE_CHECKING:
    from bigcode.coding.config import RuntimeConfig
    from bigcode.coding.context.budget import ToolBudgetState
    from bigcode.coding.context.compact import ContextCompactState
    from bigcode.coding.plan import PlanModeState
    from bigcode.coding.tools.permissions import ToolPermissionContext
    from bigcode.coding.tools.read_file_state import ReadFileState


class HistorySource(Protocol):
    """Live state read at a save point, never retained by the history."""

    config: RuntimeConfig
    effective_cwd: Path
    model_ref: str | None
    permission_context: ToolPermissionContext
    task_list_id: str
    read_file_state: ReadFileState
    loaded_skills: set[str]
    active_skills: dict[str, str]
    last_verification: dict[str, Any] | None
    compact_state: ContextCompactState
    tool_budget_state: ToolBudgetState
    team_name: str | None
    teammate_name: str | None
    team_role: str | None
    plan_state: PlanModeState
    system_prompt: str


class SessionHistory:
    def __init__(
        self,
        project_state_dir: Path,
        session_id: str,
        files: SessionFiles,
        *,
        transcript_path: Path | None = None,
        persist_snapshot: bool = True,
    ) -> None:
        self.project_state_dir = project_state_dir
        self.session_id = session_id
        self.persist_snapshot = persist_snapshot
        self._files = files
        self.transcript = Transcript(transcript_path or project_state_dir / "transcripts" / f"{session_id}.jsonl", files)
        self.messages: list[MessageBase] = []
        self._last_state_metadata_payload: dict[str, Any] | None = None

    def load_snapshot(self) -> SessionSnapshot | None:
        if not self.persist_snapshot:
            return None
        return self._files.load_snapshot(self.project_state_dir, self.session_id)

    def replay(self) -> TranscriptReplayResult:
        replayed = self.transcript.replay()
        self.messages[:] = replayed.messages
        self._last_state_metadata_payload = None
        return replayed

    def append_message(self, message: MessageBase, *, state: HistorySource | None = None) -> None:
        self.transcript.append_message(message)
        self.messages.append(message)
        if state is not None:
            self.save_snapshot(state)

    def append_messages(self, messages: Sequence[MessageBase], *, state: HistorySource | None = None) -> None:
        if not messages:
            return
        for message in messages:
            self.append_message(message)
        if state is not None:
            self.save_snapshot(state)

    def append_session_state_metadata(self, state: HistorySource) -> None:
        self._persist(state, write_snapshot=False)

    def save_snapshot(self, state: HistorySource) -> None:
        self._persist(state, write_snapshot=self.persist_snapshot)

    def _persist(self, state: HistorySource, *, write_snapshot: bool) -> None:
        shared: dict[str, Any] = {
            "session_id": self.session_id,
            "cwd": str(state.effective_cwd),
            "repo_root": str(state.config.repo_root),
            "model": state.model_ref,
            "permission_mode": state.permission_context.mode,
            "task_list_id": state.task_list_id,
            "read_file_snapshots": state.read_file_state.to_snapshot(),
            "loaded_skills": sorted(state.loaded_skills),
            "active_skills": dict(state.active_skills),
            "last_verification": dict(state.last_verification) if state.last_verification is not None else None,
            "compact_auto_failures": state.compact_state.auto_compact_failures,
            "compact_turn_index": state.compact_state.turn_index,
            "tool_budget_seen_ids": sorted(state.tool_budget_state.seen_ids),
            "tool_budget_replacements": dict(state.tool_budget_state.replacements),
            "team_name": state.team_name,
            "teammate_name": state.teammate_name,
            "team_role": state.team_role,
            "plan_state": state.plan_state.to_snapshot(),
        }
        # Step and snip state are transcript-only; keep the v2 snapshot schema unchanged.
        payload = {
            **shared,
            "compact_step_index": state.compact_state.step_index,
            "compact_snip_applied_turn": state.compact_state.snip_applied_turn,
        }
        if payload != self._last_state_metadata_payload:
            self.transcript.append_metadata("session_state_snapshot", payload)
            self._last_state_metadata_payload = payload
        if write_snapshot:
            snapshot = SessionSnapshot(
                **shared,
                transcript_path=str(self.transcript.path),
                message_count=len(self.messages),
                system_prompt=state.system_prompt,
            )
            self._files.save_snapshot(self.project_state_dir, snapshot)
