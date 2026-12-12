from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from bigcode.coding.tools.artifacts.store import ArtifactRecord
from bigcode.connections.storage.jsonio import write_json_file
from bigcode.engine.jsonutil import to_jsonable


_ARTIFACT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


class FileArtifactStore:
    def __init__(self, project_state_dir: Path, session_id: str) -> None:
        self.project_state_dir = project_state_dir
        self.session_id = session_id
        self.root = project_state_dir / "tool-results" / session_id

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
    ) -> ArtifactRecord:
        artifact_name = _validate_artifact_name(tool_use_id)

        payload = {
            "session_id": self.session_id,
            "tool_use_id": tool_use_id,
            "tool_name": tool_name,
            "created_at": time.time(),
            "output": to_jsonable(output),
            "output_metadata": to_jsonable(output_metadata or {}),
            "run_metadata": to_jsonable(run_metadata or {}),
            "is_error": is_error,
            "error_message": error_message,
        }
        original_chars = len(_json_dumps(payload["output"]))
        payload["original_chars"] = original_chars

        path = self._path_for(artifact_name)
        write_json_file(path, payload)
        return ArtifactRecord(
            artifact_path=str(path),
            session_id=self.session_id,
            tool_use_id=tool_use_id,
            tool_name=tool_name,
            original_chars=original_chars,
            created_at=payload["created_at"],
        )

    def _path_for(self, artifact_name: str) -> Path:
        artifact_name = _validate_artifact_name(artifact_name)
        path = (self.root / f"{artifact_name}.json").resolve(strict=False)
        root = self.root.resolve(strict=False)
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise RuntimeError("Artifact path escaped session store.") from exc
        return path


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _validate_artifact_name(artifact_name: str) -> str:
    if not _ARTIFACT_ID_RE.fullmatch(artifact_name):
        raise RuntimeError("Invalid artifact name.")
    return artifact_name
