from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, TYPE_CHECKING

from bigcode.coding.config import RuntimeConfig
from bigcode.coding.ports import FileReader, SandboxPlatform
from bigcode.coding.tools.permissions import ToolPermissionContext

if TYPE_CHECKING:
    from .session import AgentSession


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for path in paths:
        resolved = path.resolve(strict=False)
        if resolved in seen:
            continue
        seen.add(resolved)
        out.append(resolved)
    return out


def _config_with_runtime_paths(config: RuntimeConfig, cwd: Path, workspace_roots: list[Path]) -> RuntimeConfig:
    return replace(config, cwd=cwd, workspace_roots=_dedupe_paths(workspace_roots))


def _team_sandbox_paths(session: AgentSession) -> tuple[list[Path], list[Path]]:
    extra_write, extra_read = _linked_git_metadata_sandbox_paths(
        getattr(session, "effective_cwd", Path(session.config.cwd)), session.services.reader
    )

    if getattr(session, "team_role", None) != "lead" or not getattr(session, "team_name", None):
        return extra_write, extra_read

    repo_root = getattr(session.config, "repo_root", None)
    if repo_root is None:
        return extra_write, extra_read

    read_roots: list[Path] = [session.config.project_state_dir / "worktrees", *extra_read]
    team_manager = getattr(session, "team_manager", None)
    if team_manager is not None:
        team = team_manager.get_team(session.team_name)
        if team is not None:
            for member in team.members:
                if member.worktree_path:
                    read_roots.append(Path(member.worktree_path))

    write_roots = [Path(repo_root), *extra_write]
    return _dedupe_paths(write_roots), _dedupe_paths(read_roots)


def _linked_git_metadata_sandbox_paths(cwd: Path, reader: FileReader) -> tuple[list[Path], list[Path]]:
    gitdir, commondir = _resolve_linked_git_metadata_paths(cwd, reader)
    if gitdir is None:
        return [], []

    read_roots = [gitdir]
    if commondir is not None:
        read_roots.append(commondir)
    return [gitdir], _dedupe_paths(read_roots)


def _resolve_linked_git_metadata_paths(cwd: Path, reader: FileReader) -> tuple[Path | None, Path | None]:
    git_file = cwd / ".git"
    try:
        if not reader.is_file(git_file):
            return None, None
        content = reader.read_text(git_file).strip()
    except OSError:
        return None, None

    if not content.startswith("gitdir:"):
        return None, None

    gitdir_text = content.split(":", 1)[1].strip()
    if not gitdir_text:
        return None, None

    gitdir = Path(gitdir_text)
    if not gitdir.is_absolute():
        gitdir = (cwd / gitdir).resolve(strict=False)
    else:
        gitdir = gitdir.resolve(strict=False)

    commondir = gitdir
    commondir_file = gitdir / "commondir"
    try:
        if reader.exists(commondir_file):
            commondir_text = reader.read_text(commondir_file).strip()
            if commondir_text:
                commondir_path = Path(commondir_text)
                if commondir_path.is_absolute():
                    commondir = commondir_path.resolve(strict=False)
                else:
                    commondir = (gitdir / commondir_path).resolve(strict=False)
    except OSError:
        commondir = gitdir

    return gitdir, commondir


def _init_sandbox_config(
    *,
    config: RuntimeConfig,
    permission_context: ToolPermissionContext,
    extra_allow_write: list[Path] | None = None,
    extra_allow_read: list[Path] | None = None,
    reader: FileReader,
    sandbox: SandboxPlatform,
) -> Any | None:
    if config.sandbox_config is None:
        return None
    from bigcode.coding.sandbox import derive_sandbox_config

    host = sandbox.detect_platform()
    if host not in ("linux", "wsl"):
        if config.sandbox_config.fail_if_unavailable:
            raise SystemExit(
                f"sandbox.enabled is set but {host} is not supported "
                f"(requires Linux or WSL2)."
            )
        return None

    deps = sandbox.check_dependencies()
    if deps.errors:
        if config.sandbox_config.fail_if_unavailable:
            raise SystemExit(
                f"sandbox.enabled is set but dependencies are missing: "
                f"{', '.join(deps.errors)}"
            )
        return None

    return derive_sandbox_config(
        permission_context=permission_context,
        sandbox_config=config.sandbox_config,
        cwd=config.cwd,
        workspace_roots=config.workspace_roots,
        config_roots=config.config_roots,
        skill_roots=config.skill_roots,
        agent_roots=config.agent_roots,
        bigcode_home=config.bigcode_home,
        temp_dir=sandbox.temp_dir(),
        extra_allow_write=extra_allow_write or [],
        extra_allow_read=extra_allow_read or [],
        path_exists=reader.exists,
    )
