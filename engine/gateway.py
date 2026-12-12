from __future__ import annotations

from typing import Any

from bigcode.engine.jsonutil import to_jsonable


EVENT_SCHEMA_VERSION = 1


def serialize_agent_event(event: Any) -> dict[str, Any]:
    payload = to_jsonable(event)
    if not isinstance(payload, dict):
        raise TypeError("Agent events must serialize to JSON objects.")
    return {"schema_version": EVENT_SCHEMA_VERSION, **payload}
