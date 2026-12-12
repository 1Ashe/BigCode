from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bigcode.coding.sandbox.models import SandboxConfig, SandboxDependencyCheck




def detect_platform() -> str:
    if os.name != "posix":
        return "unsupported"
    try:
        version = Path("/proc/version").read_text()
        if "microsoft" in version.lower() or "wsl" in version.lower():
            try:
                kernel = version.strip().split()[2]
                major_str = kernel.split(".")[0]
                major = int(major_str) if major_str.isdigit() else 0
                if major >= 5:
                    return "wsl"
                minor_str = kernel.split(".")[1] if "." in kernel else "0"
                minor = int(minor_str) if minor_str.isdigit() else 0
                if major == 4 and minor >= 19:
                    return "wsl"
                return "unsupported"
            except Exception:
                return "wsl"
        return "linux"
    except OSError:
        return "linux"




def check_dependencies() -> SandboxDependencyCheck:
    from .models import SandboxDependencyCheck

    result = SandboxDependencyCheck()

    if not shutil.which("bwrap"):
        result.errors.append(
            "bwrap not found. Install bubblewrap: sudo apt install bubblewrap"
        )

    if not shutil.which("socat"):
        result.warnings.append(
            "socat not found; network domain filtering will use full network isolation "
            "instead of proxy-based filtering. Install socat for domain-level filtering."
        )

    return result




def should_use_sandbox(
    *,
    command: str,
    dangerously_disable_sandbox: bool,
    config: SandboxConfig | None,
) -> bool:
    if config is None or not config.enabled:
        return False

    platform = detect_platform()
    if platform not in ("linux", "wsl"):
        return False

    if dangerously_disable_sandbox and config.allow_unsandboxed_commands:
        return False

    if config.excluded_commands:
        stripped = command.strip()
        for excluded in config.excluded_commands:
            if _command_matches_excluded(stripped, excluded):
                return False

    return True


def _command_matches_excluded(command: str, pattern: str) -> bool:
    if pattern.endswith(" *"):
        prefix = pattern[:-2]
        return command == prefix or command.startswith(prefix + " ")
    if " " not in pattern:
        parts = command.split()
        if not parts:
            return False
        if parts[0] == pattern:
            return True
        return False
    return command == pattern or command.startswith(pattern + " ")




class BubblewrapBuilder:

    def __init__(self, config: SandboxConfig):
        self._config = config
        self._fs = config.filesystem

    def build(
        self, command: str, *, shell_path: str = "/bin/bash", chdir: str, tmp_dir: str
    ) -> list[str]:
        args = ["bwrap"]

        args += ["--unshare-all"]
        args += ["--share-net"]

        for sys_dir in ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"]:
            if os.path.exists(sys_dir):
                args += ["--ro-bind", sys_dir, sys_dir]

        args += ["--proc", "/proc"]
        args += ["--dev", "/dev"]
        args += ["--tmpfs", "/tmp"]

        args += ["--bind", tmp_dir, tmp_dir]

        args += ["--bind", chdir, chdir]
        args += ["--chdir", chdir]

        seen_write: set[str] = set()
        for path in sorted(set(self._fs.allow_write), key=lambda p: (p.count("/"), p)):
            if path in seen_write:
                continue
            seen_write.add(path)
            if os.path.exists(path):
                args += ["--bind", path, path]

        for path in self._fs.deny_write:
            if os.path.exists(path):
                args += ["--ro-bind", path, path]
            else:
                args += ["--ro-bind", "/dev/null", path]

        for path in self._fs.deny_read:
            args += ["--ro-bind", "/dev/null", path]

        for path in self._fs.allow_read:
            if os.path.exists(path):
                args += ["--ro-bind", path, path]

        network = self._config.network
        if network.allowed_domains or network.denied_domains:
            args = [a for a in args if a != "--share-net"]
            args += ["--unshare-net"]

        args += ["--clearenv"]
        args += ["--setenv", "PATH", "/usr/bin:/bin:/usr/local/bin"]
        home = os.environ.get("HOME", "/root")
        args += ["--setenv", "HOME", home]
        args += ["--setenv", "TMPDIR", tmp_dir]
        args += ["--setenv", "TMP", tmp_dir]

        args += ["--die-with-parent"]
        args += ["--new-session"]

        args += ["--", shell_path, "-c", command]
        return args




def scrub_after_command(scrub_paths: list[str]) -> None:
    for path in scrub_paths:
        try:
            p = Path(path)
            if p.is_dir():
                shutil.rmtree(path)
            elif p.exists():
                p.unlink()
        except OSError:
            pass


class HostSandbox:
    """Reports this machine's support for the sandbox."""

    def detect_platform(self) -> str:
        return detect_platform()

    def check_dependencies(self) -> SandboxDependencyCheck:
        return check_dependencies()

    def temp_dir(self) -> str:
        import tempfile

        return tempfile.gettempdir()
