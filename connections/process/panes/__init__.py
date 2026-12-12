"""Teammates in their own terminal pane: tmux, or iTerm2 through its it2 command."""
from __future__ import annotations

from pathlib import Path

from bigcode.coding.ports import PaneInfo
from bigcode.coding.teams.models import BackendType

from .iterm2 import spawn_iterm2_teammate
from .tmux import kill_pane, send_keys_to_pane, spawn_tmux_teammate


class TerminalPanes:
    def stage_prompt(self, prompt_file: Path, prompt: str, transcript_path: Path) -> None:
        prompt_file.parent.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text(prompt, encoding="utf-8")
        transcript_path.parent.mkdir(parents=True, exist_ok=True)

    def spawn(self, backend: str, **options) -> PaneInfo:
        # Only tmux reports a pane id; iTerm2 sessions are addressed by their session id.
        if backend == BackendType.TMUX.value:
            return PaneInfo(spawn_tmux_teammate(**options).pane_id)
        spawn_iterm2_teammate(**options)
        return PaneInfo("")

    def send_keys(self, pane_id: str, keys: str = "") -> None:
        send_keys_to_pane(pane_id, keys)

    def kill(self, pane_id: str) -> None:
        kill_pane(pane_id)
