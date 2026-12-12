from __future__ import annotations

from dataclasses import replace
from typing import Any

from .base import ToolResult, ToolRunResult


def limit_text(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    head = text[: max_chars // 2]
    tail = text[-max_chars // 2 :]
    return f"{head}\n\n[... truncated {len(text) - max_chars} chars ...]\n\n{tail}", True


def limit_tool_run_result(result: ToolRunResult[Any], max_chars: int) -> ToolRunResult[Any]:
    if result.output is None:
        return result
    data = result.output.data
    limited, truncated = _limit_value(data, max_chars)
    if not truncated:
        return result
    metadata = dict(result.output.metadata)
    metadata["truncated"] = True
    return replace(result, output=ToolResult(data=limited, metadata=metadata), metadata={**result.metadata, "truncated": True})


def _limit_value(value: Any, max_chars: int) -> tuple[Any, bool]:
    if isinstance(value, str):
        return limit_text(value, max_chars)
    if isinstance(value, dict):
        changed = False
        out: dict[str, Any] = {}
        remaining = max_chars
        for key, item in value.items():
            limited, truncated = _limit_value(item, max(1000, remaining))
            out[key] = limited
            changed = changed or truncated
            remaining -= len(str(limited))
            if remaining <= 0:
                out["__truncated__"] = True
                return out, True
        return out, changed
    if isinstance(value, list):
        out = []
        changed = False
        remaining = max_chars
        for item in value:
            limited, truncated = _limit_value(item, max(1000, remaining))
            out.append(limited)
            changed = changed or truncated
            remaining -= len(str(limited))
            if remaining <= 0:
                out.append({"__truncated__": True})
                return out, True
        return out, changed
    return value, False
