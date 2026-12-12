from __future__ import annotations

import ipaddress
import re
import shlex
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from bigcode.coding.ports import FileOperations

from ..base import PermissionDecision, ToolExecutionContext
from .models import (
    COMPLEX_SHELL_RE,
    MUTATING_BASH,
    READ_ONLY_BASH,
    SENSITIVE_NAMES,
    SYSTEM_DENY_PREFIXES,
    PermissionTarget,
)


_DANGEROUS_COMMAND_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(^|\s)(sudo|su)(\s|$)"), "Privilege escalation commands are denied."),
    (re.compile(r"rm\s+-[^\n]*r[^\n]*f\s+(/|~|\$HOME)(\s|$)"), "Broad recursive deletion is denied."),
]


class DangerousCommandDetector:

    def __init__(self, extra_patterns: list[tuple[re.Pattern, str]] | None = None) -> None:
        self._patterns: list[tuple[re.Pattern, str]] = list(_DANGEROUS_COMMAND_PATTERNS)
        if extra_patterns:
            self._patterns.extend(extra_patterns)

    def detect(self, command: str) -> tuple[bool, str | None]:
        stripped = command.strip()
        for pattern, reason in self._patterns:
            if pattern.search(stripped):
                return True, reason
        return False, None

    def add_pattern(self, regex: re.Pattern, reason: str) -> None:
        self._patterns.append((regex, reason))


_default_detector = DangerousCommandDetector()



def check_hard_deny(target: PermissionTarget, ctx: ToolExecutionContext) -> str | None:

    if target.path is not None:
        name = target.path.name
        if name in SENSITIVE_NAMES or name.endswith(".pem"):
            return f"Access to sensitive file {name!r} is denied."
        try:
            resolved = _resolve_existing_or_parent(ctx.fs, ctx.cwd, target.path)
        except Exception as exc:
            return f"Path could not be resolved safely: {exc}"
        if target.category in {"write", "edit", "delete"}:
            for prefix in SYSTEM_DENY_PREFIXES:
                if _is_relative_to(resolved, prefix):
                    return f"Writes to system path {prefix} are denied."

    if target.command:
        hit, reason = _default_detector.detect(target.command)
        if hit:
            return reason

    if target.network_url:
        parsed = urlparse(target.network_url)
        if parsed.scheme not in {"http", "https"}:
            return "Only http and https URLs are allowed."
        if not parsed.hostname:
            return "URL must include a host."
        if _is_unsafe_network_host(parsed.hostname):
            return "Localhost, metadata, and private network targets are denied."

    return None



_LEAD_FORBIDDEN_GIT_SUBCOMMANDS = {"add", "commit", "config", "push"}
_GIT_OPTIONS_WITH_VALUE = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--exec-path",
    "--super-prefix",
}


def check_team_lead_git_boundary(target: PermissionTarget, ctx: ToolExecutionContext) -> PermissionDecision | None:

    if target.tool_name != "Bash" or not target.command:
        return None

    identity = ctx.services.identity()
    if identity.team_role != "lead" or not identity.team_name:
        return None

    git_invocations = _git_invocations(target.command)
    for parts in git_invocations:
        subcommand = _git_subcommand(parts)
        if subcommand in _LEAD_FORBIDDEN_GIT_SUBCOMMANDS:
            return PermissionDecision(
                "deny",
                message=(
                    "Team leads may only integrate teammate worktrees; "
                    "`git add`, `git commit`, `git config`, and `git push` are reserved for the user."
                ),
                reason="team-lead-git-boundary",
                decision_reason={"type": "safetyCheck"},
            )

    if len(git_invocations) == 1 and _is_allowed_no_commit_git_integration(git_invocations[0]):
        return PermissionDecision(
            "allow",
            message="Team lead no-commit git integration allowed.",
            updated_input=target.raw,
            decision_reason={"type": "mode"},
        )

    return None

def check_safety_for_target(
    target: PermissionTarget, ctx: ToolExecutionContext
) -> PermissionDecision | None:

    decision = check_team_lead_git_boundary(target, ctx)
    if decision is not None:
        return decision

    message = check_hard_deny(target, ctx)
    if message:
        return PermissionDecision(
            "deny", message=message, reason=message,
            decision_reason={"type": "safetyCheck"},
        )
    if target.tool_name == "Bash" and target.command:
        kind = classify_bash(target.command)
        if kind == "danger":
            return PermissionDecision(
                "deny", message="Dangerous shell command denied.",
                reason="bash-danger", decision_reason={"type": "safetyCheck"},
            )
        if kind == "unknown":
            return PermissionDecision(
                "ask", message="Shell command is not provably read-only.",
                reason="bash-unknown", decision_reason={"type": "safetyCheck"},
            )
    return None


def _git_invocations(command: str) -> list[list[str]]:

    invocations: list[list[str]] = []
    for segment in re.split(r"(?:&&|\|\||;|\|)", command):
        segment = segment.strip()
        if not segment:
            continue
        try:
            parts = shlex.split(segment)
        except ValueError:
            continue
        if _git_executable_index(parts) is not None:
            invocations.append(parts)
    return invocations


def _git_executable_index(parts: list[str]) -> int | None:
    index = 0
    while index < len(parts) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", parts[index]):
        index += 1
    if index < len(parts) and Path(parts[index]).name == "git":
        return index
    return None


def _git_subcommand(parts: list[str]) -> str | None:
    index = _git_executable_index(parts)
    if index is None:
        return None
    index += 1
    while index < len(parts):
        part = parts[index]
        if part == "--":
            return None
        if part in _GIT_OPTIONS_WITH_VALUE:
            index += 2
            continue
        if any(part.startswith(option + "=") for option in _GIT_OPTIONS_WITH_VALUE if option.startswith("--")):
            index += 1
            continue
        if part.startswith("-"):
            index += 1
            continue
        return part
    return None


def _git_subcommand_args(parts: list[str]) -> tuple[str | None, list[str]]:
    index = _git_executable_index(parts)
    if index is None:
        return None, []
    index += 1
    while index < len(parts):
        part = parts[index]
        if part == "--":
            return None, []
        if part in _GIT_OPTIONS_WITH_VALUE:
            index += 2
            continue
        if any(part.startswith(option + "=") for option in _GIT_OPTIONS_WITH_VALUE if option.startswith("--")):
            index += 1
            continue
        if part.startswith("-"):
            index += 1
            continue
        return part, parts[index + 1:]
    return None, []


def _is_allowed_no_commit_git_integration(parts: list[str]) -> bool:
    subcommand, args = _git_subcommand_args(parts)
    if subcommand == "merge":
        return "--no-commit" in args and "--commit" not in args
    if subcommand == "cherry-pick":
        return ("--no-commit" in args or "-n" in args) and "--commit" not in args
    return False



def classify_bash(command: str) -> Literal["read", "mutate", "danger", "unknown"]:

    command = command.strip()
    if not command:
        return "read"
    if re.search(r"(^|\s)(sudo|su)(\s|$)", command):
        return "danger"
    if COMPLEX_SHELL_RE.search(command):
        return "unknown"
    try:
        parts = shlex.split(command)
    except ValueError:
        return "unknown"
    if not parts:
        return "read"
    exe = Path(parts[0]).name
    if exe == "git" and len(parts) > 1:
        sub = parts[1]
        if sub == "branch":
            if any(
                part in {"-d", "-D", "--delete", "--move", "-m", "-M", "--copy", "-c", "-C"}
                for part in parts[2:]
            ):
                return "mutate"
            read_flags = {
                "-a", "-r", "-v", "-vv", "--all", "--remotes", "--verbose",
                "--list", "--show-current", "--contains", "--merged", "--no-merged",
            }
            return (
                "read"
                if all(part.startswith("-") and part in read_flags for part in parts[2:])
                else ("read" if len(parts) == 2 else "mutate")
            )
        if sub in {"status", "diff", "show", "log", "rev-parse", "ls-files", "grep", "blame"}:
            return "read"
        return "mutate"
    if exe == "find":
        if any(part in {"-delete", "-exec", "-execdir", "-ok", "-okdir"} for part in parts[1:]):
            return "mutate"
        return "read"
    if exe == "sed":
        if any(part == "-i" or part.startswith("-i") for part in parts[1:]):
            return "mutate"
        return "read"
    if exe in {"python", "python3", "node", "ruby", "perl", "bash", "sh"}:
        if len(parts) == 2 and parts[1] in {"--version", "-V", "-v"}:
            return "read"
        return "unknown"
    if exe in READ_ONLY_BASH:
        return "read"
    if exe in MUTATING_BASH:
        return "mutate"
    return "unknown"



def _resolve_existing_or_parent(fs: FileOperations, cwd: Path, path: Path) -> Path:

    candidate = path if path.is_absolute() else cwd / path
    if fs.exists(candidate):
        return fs.resolve_strict(candidate)
    return fs.resolve_strict(candidate.parent) / candidate.name


def _inside_any(path: Path, roots: list[Path]) -> bool:
    return any(_is_relative_to(path, root) for root in roots)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def _is_unsafe_network_host(hostname: str) -> bool:

    host = hostname.strip("[]").lower()
    if host in {"localhost", "localhost.localdomain", "metadata.google.internal"} or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(
        ip.is_loopback or ip.is_link_local or ip.is_private
        or ip.is_unspecified or ip.is_multicast or ip.is_reserved
    )
