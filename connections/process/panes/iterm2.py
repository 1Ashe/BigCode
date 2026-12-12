from __future__ import annotations

import logging
import shlex
import subprocess
from dataclasses import dataclass

from bigcode.connections.process.panes.tmux import build_cli_command

log = logging.getLogger(__name__)


@dataclass
class ITermPaneInfo:
    session_id: str


class ITermSpawnError(Exception):
    pass


def _run_it2(*args: str) -> str:
    result = subprocess.run(
        ["it2", *args],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        raise ITermSpawnError(f"it2 {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def spawn_iterm2_teammate(
    team_name: str,
    teammate_name: str,
    agent_id: str,
    worktree_path: str,
    prompt: str,
    prompt_file: str = "",
    agent_type: str = "",
    model: str = "",
    mailbox_dir: str = "",
    transcript_path: str = "",
    repo_root: str = "",
    project_state_dir: str = "",
    task_list_id: str = "",
    permission_mode: str = "auto",
    max_turns: int | None = None,
) -> ITermPaneInfo:
    cli_cmd = build_cli_command(
        team_name=team_name,
        teammate_name=teammate_name,
        agent_id=agent_id,
        worktree_path=worktree_path,
        prompt=prompt,
        prompt_file=prompt_file,
        agent_type=agent_type,
        model=model,
        mailbox_dir=mailbox_dir,
        transcript_path=transcript_path,
        repo_root=repo_root,
        project_state_dir=project_state_dir,
        task_list_id=task_list_id,
        permission_mode=permission_mode,
        max_turns=max_turns,
    )

    try:
        session_id = _run_it2("split-pane", "--command", f"/bin/zsh -c {shlex.quote(cli_cmd)}")
    except ITermSpawnError as e:
        raise ITermSpawnError(f"Failed to spawn iTerm2 pane for {teammate_name}: {e}") from e

    log.info("Spawned iTerm2 teammate %s in session %s", teammate_name, session_id)
    return ITermPaneInfo(session_id=session_id)
