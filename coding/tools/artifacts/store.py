from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from bigcode.engine.jsonutil import to_jsonable


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_path: str
    session_id: str
    tool_use_id: str
    tool_name: str
    original_chars: int
    created_at: float


class ArtifactStore(Protocol):
    """Where oversized tool results are written; the session supplies the implementation."""

    def write_tool_output(
        self,
        *,
        tool_use_id: str,
        tool_name: str,
        output: Any,
        output_metadata: dict[str, Any] | None = None,
        run_metadata: dict[str, Any] | None = None,
        is_error: bool = False,
        error_message: str = "",
    ) -> ArtifactRecord: ...


def serialized_chars(value: Any) -> int:
    return len(_json_dumps(to_jsonable(value)))


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
