from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from bigcode.coding.tools.permissions.models import SYSTEM_DENY_PREFIXES

if TYPE_CHECKING:
    from bigcode.coding.tools.permissions.models import ToolPermissionContext

from .models import FilesystemSandboxConfig, SandboxConfig


_BARE_GIT_REPO_FILES = ["HEAD", "objects", "refs", "hooks", "config"]
_VIRTUAL_RUNTIME_DENY_EXCLUSIONS = {Path("/dev"), Path("/proc"), Path("/sys")}


def _detect_bare_git_repo_files(cwd: Path, path_exists: Callable[[Path], bool]) -> tuple[list[str], list[str]]:
    deny: list[str] = []
    scrub: list[str] = []
    for name in _BARE_GIT_REPO_FILES:
        p = cwd / name
        try:
            if path_exists(p):
                deny.append(str(p))
            else:
                scrub.append(str(p))
        except OSError:
            pass
    return deny, scrub




def _collect_hard_deny_write_paths(
    cwd: Path,
    path_exists: Callable[[Path], bool],
) -> tuple[list[str], list[str]]:
    deny: list[str] = []

    for prefix in SYSTEM_DENY_PREFIXES:
        if prefix in _VIRTUAL_RUNTIME_DENY_EXCLUSIONS:
            continue
        deny.append(str(prefix))

    bare_deny, bare_scrub = _detect_bare_git_repo_files(cwd, path_exists)
    deny.extend(bare_deny)

    return deny, bare_scrub




def derive_sandbox_config(
    permission_context: ToolPermissionContext,
    sandbox_config: SandboxConfig | None,
    *,
    cwd: Path,
    workspace_roots: list[Path],
    config_roots: list[Path],
    skill_roots: list[Path],
    agent_roots: list[Path],
    bigcode_home: Path,
    temp_dir: str,
    extra_allow_write: list[Path] | None = None,
    extra_allow_read: list[Path] | None = None,
    path_exists: Callable[[Path], bool],
) -> SandboxConfig:
    if sandbox_config is None:
        return SandboxConfig(enabled=False)

    fs = FilesystemSandboxConfig(
        allow_write=list(sandbox_config.filesystem.allow_write),
        deny_write=list(sandbox_config.filesystem.deny_write),
        deny_read=list(sandbox_config.filesystem.deny_read),
        allow_read=list(sandbox_config.filesystem.allow_read),
    )

    fs.allow_write.append(str(cwd))
    fs.allow_write.append(temp_dir)
    for root in workspace_roots:
        fs.allow_write.append(str(root))
    for root in extra_allow_write or []:
        fs.allow_write.append(str(root.resolve(strict=False)))

    for rule in permission_context.always_allow:
        if rule.tool_name in ("Edit", "Write") and rule.pattern:
            resolved = _resolve_sandbox_path(rule.pattern, cwd, path_exists)
            if resolved:
                fs.allow_write.append(resolved)

    hard_deny, scrub_paths = _collect_hard_deny_write_paths(cwd, path_exists)
    for path in hard_deny:
        if path not in fs.deny_write:
            fs.deny_write.append(path)

    for rule in permission_context.always_deny:
        if rule.tool_name in ("Edit", "Write") and rule.pattern:
            resolved = _resolve_sandbox_path(rule.pattern, cwd, path_exists)
            if resolved:
                fs.deny_write.append(resolved)

    for rule in permission_context.always_deny:
        if rule.tool_name == "Read" and rule.pattern:
            resolved = _resolve_sandbox_path(rule.pattern, cwd, path_exists)
            if resolved:
                fs.deny_read.append(resolved)
    for root in extra_allow_read or []:
        fs.allow_read.append(str(root.resolve(strict=False)))

    network = sandbox_config.network
    allowed_domains = list(network.allowed_domains)
    denied_domains = list(network.denied_domains)
    for rule in permission_context.always_allow:
        if rule.tool_name == "WebFetch" and rule.pattern and rule.pattern.startswith("domain:"):
            domain = rule.pattern[len("domain:"):]
            if domain and domain not in allowed_domains:
                allowed_domains.append(domain)
    for rule in permission_context.always_deny:
        if rule.tool_name == "WebFetch" and rule.pattern and rule.pattern.startswith("domain:"):
            domain = rule.pattern[len("domain:"):]
            if domain and domain not in denied_domains:
                denied_domains.append(domain)

    from .models import NetworkSandboxConfig
    network = NetworkSandboxConfig(
        allowed_domains=allowed_domains,
        denied_domains=denied_domains,
        allow_local_binding=network.allow_local_binding,
        allow_all_unix_sockets=network.allow_all_unix_sockets,
    )

    return SandboxConfig(
        enabled=sandbox_config.enabled,
        auto_allow_bash_if_sandboxed=sandbox_config.auto_allow_bash_if_sandboxed,
        allow_unsandboxed_commands=sandbox_config.allow_unsandboxed_commands,
        fail_if_unavailable=sandbox_config.fail_if_unavailable,
        enable_weaker_nested_sandbox=sandbox_config.enable_weaker_nested_sandbox,
        network=network,
        filesystem=fs,
        excluded_commands=list(sandbox_config.excluded_commands),
        scrub_paths=scrub_paths,
    )




def _resolve_sandbox_path(pattern: str, cwd: Path, path_exists: Callable[[Path], bool]) -> str | None:
    if pattern.startswith("//"):
        return pattern[1:]
    if pattern.startswith("~"):
        return str(Path(pattern).expanduser())
    if pattern.startswith("/"):
        return str((cwd / pattern.lstrip("/")).resolve())
    if any(c in pattern for c in "*?[]"):
        return _resolve_glob_prefix(pattern, cwd, path_exists)
    return str((cwd / pattern).resolve())


def _resolve_glob_prefix(pattern: str, cwd: Path, path_exists: Callable[[Path], bool]) -> str | None:
    clean = pattern.rstrip("/")
    if clean.endswith("/**"):
        clean = clean[:-3]
    first_glob = min(
        (i for i, c in enumerate(clean) if c in "*?[]"),
        default=len(clean),
    )
    prefix = clean[:first_glob].rstrip("/")
    if not prefix:
        return str(cwd)
    resolved = (cwd / prefix).resolve()
    if path_exists(resolved):
        return str(resolved)
    return str(cwd)
