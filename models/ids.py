from __future__ import annotations

import hashlib
import re
import secrets
import time
from pathlib import Path


_SAFE_RE = re.compile(r"[^A-Za-z0-9_-]+")


def new_id(prefix: str) -> str:
    return f"{prefix}_{int(time.time() * 1000):x}_{secrets.token_hex(4)}"


def safe_slug(value: str, *, fallback: str = "session") -> str:
    value = _SAFE_RE.sub("-", value.strip()).strip("-")
    return value[:80] or fallback


def project_id_for_path(path: Path) -> str:
    resolved = str(path.resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]
    return f"{safe_slug(path.name, fallback='project')}-{digest}"

