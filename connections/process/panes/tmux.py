from __future__ import annotations

import logging
import shlex
import subprocess
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class TmuxPaneInfo:
    pane_id: str
    session: str


class TmuxSpawnError(Exception):
    pass


def _run_tmux(*args: str) -> str:
    result = subprocess.run(
        ["tmux", *args],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        raise TmuxSpawnError(f"tmux {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def build_cli_command(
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
) -> str:
    parts = ["python", "-m", "bigcode", "run"]
    parts.extend(["--cwd", worktree_path])
    if model:
        parts.extend(["--model", model])
    if prompt:
        parts.append(prompt)
    env_parts = [
        ("BIGCODE_TEAM_NAME", team_name),
        ("BIGCODE_TEAMMATE_NAME", teammate_name),
        ("BIGCODE_TEAM_AGENT_ID", agent_id),
        ("BIGCODE_TEAM_ROLE", "teammate"),
        ("BIGCODE_TEAM_PERMISSION_MODE", permission_mode),
    ]
    if agent_type:
        env_parts.append(("BIGCODE_TEAM_AGENT_TYPE", agent_type))
    if mailbox_dir:
        env_parts.append(("BIGCODE_TEAM_MAILBOX_DIR", mailbox_dir))
    if prompt_file:
        env_parts.append(("BIGCODE_TEAM_PROMPT_FILE", prompt_file))
    if transcript_path:
        env_parts.append(("BIGCODE_TEAM_TRANSCRIPT_PATH", transcript_path))
    if repo_root:
        env_parts.append(("BIGCODE_TEAM_REPO_ROOT", repo_root))
    if project_state_dir:
        env_parts.append(("BIGCODE_TEAM_PROJECT_STATE_DIR", project_state_dir))
    if task_list_id:
        env_parts.append(("BIGCODE_TASK_LIST_ID", task_list_id))
    if max_turns is not None:
        env_parts.append(("BIGCODE_TEAM_MAX_TURNS", str(max_turns)))
    env_prefix = " ".join(f"{key}={shlex.quote(value)}" for key, value in env_parts)
    cmd = " ".join(shlex.quote(part) for part in parts)
    return f"{env_prefix} {cmd}"


def spawn_tmux_teammate(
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
) -> TmuxPaneInfo:
    window_name = f"{team_name}-{teammate_name}"

    try:
        pane_id = _run_tmux(
            "split-window",
            "-h",
            "-P",
            "-F", "#{pane_id}",
            "-t", f"{team_name}",
        )
    except TmuxSpawnError:
        try:
            _run_tmux("new-window", "-t", f"{team_name}", "-n", window_name, "-P", "-F", "#{pane_id}")
            pane_id = _run_tmux(
                "split-window",
                "-h",
                "-P",
                "-F", "#{pane_id}",
                "-t", f"{team_name}:{window_name}",
            )
        except TmuxSpawnError:
            _run_tmux("new-session", "-d", "-s", team_name, "-n", window_name)
            pane_id = _run_tmux(
                "list-panes",
                "-t", f"{team_name}:{window_name}",
                "-F", "#{pane_id}",
            ).split("\n")[0]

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
    _run_tmux("send-keys", "-t", pane_id, cli_cmd, "Enter")

    log.info("Spawned tmux teammate %s in pane %s", teammate_name, pane_id)
    return TmuxPaneInfo(pane_id=pane_id, session=team_name)


def send_keys_to_pane(pane_id: str, keys: str = "") -> None:
    try:
        _run_tmux("send-keys", "-t", pane_id, keys, "Enter")
    except TmuxSpawnError:
        log.warning("Failed to send keys to tmux pane %s", pane_id)


def kill_pane(pane_id: str) -> None:
    try:
        _run_tmux("kill-pane", "-t", pane_id)
    except TmuxSpawnError:
        pass
