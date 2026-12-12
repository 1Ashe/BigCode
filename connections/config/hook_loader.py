from __future__ import annotations

from typing import Any

from bigcode.coding.hooks.conditions import ConditionParseError, parse_condition
from bigcode.coding.hooks.events import LifecycleEvent
from bigcode.coding.hooks.models import Action, Hook


class HookConfigError(Exception):
    pass


_VALID_EVENTS = {event.value for event in LifecycleEvent}
_VALID_ACTION_TYPES = {"command", "prompt", "http", "agent"}
_REQUIRED_FIELDS: dict[str, list[str]] = {
    "command": ["command"],
    "prompt": ["message"],
    "http": ["url"],
    "agent": ["prompt"],
}


def load_hooks(raw_hooks: list[dict[str, Any]] | None) -> list[Hook]:
    if not raw_hooks:
        return []

    hooks: list[Hook] = []
    for index, entry in enumerate(raw_hooks):
        label = _identify(entry, index) if isinstance(entry, dict) else f"hook #{index + 1}"
        if not isinstance(entry, dict):
            raise HookConfigError(f"{label}: must be an object")

        event = entry.get("event")
        if not event:
            raise HookConfigError(f"{label}: missing 'event' field")
        if event not in _VALID_EVENTS:
            raise HookConfigError(f"{label}: invalid event {event!r}; must be one of: {', '.join(sorted(_VALID_EVENTS))}")

        raw_action = entry.get("action")
        if not isinstance(raw_action, dict):
            raise HookConfigError(f"{label}: missing or invalid 'action' field")
        action_type = raw_action.get("type")
        if action_type not in _VALID_ACTION_TYPES:
            raise HookConfigError(
                f"{label}: invalid action type {action_type!r}; must be one of: {', '.join(sorted(_VALID_ACTION_TYPES))}"
            )

        for field_name in _REQUIRED_FIELDS[action_type]:
            if not raw_action.get(field_name):
                raise HookConfigError(f"{label}: action type {action_type!r} requires '{field_name}' field")

        reject = bool(entry.get("reject", False))
        if reject and event != LifecycleEvent.PRE_TOOL_USE.value:
            raise HookConfigError(f"{label}: 'reject' can only be used with 'pre_tool_use' event")

        async_exec = bool(entry.get("async", False))
        if async_exec and event == LifecycleEvent.PRE_TOOL_USE.value:
            raise HookConfigError(f"{label}: 'async' cannot be used with 'pre_tool_use' event")

        condition = None
        raw_if = entry.get("if")
        if raw_if:
            try:
                condition = parse_condition(str(raw_if))
            except ConditionParseError as exc:
                raise HookConfigError(f"{label}: condition error: {exc}") from exc

        timeout = raw_action.get("timeout", 30)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
            raise HookConfigError(f"{label}: timeout must be a positive integer")

        headers = raw_action.get("headers", {})
        if headers is None:
            headers = {}
        if not isinstance(headers, dict):
            raise HookConfigError(f"{label}: action.headers must be an object")

        action = Action(
            type=str(action_type),
            command=str(raw_action.get("command", "")),
            message=str(raw_action.get("message", "")),
            url=str(raw_action.get("url", "")),
            method=str(raw_action.get("method", "POST")),
            body=str(raw_action.get("body", "")),
            headers={str(key): str(value) for key, value in headers.items()},
            prompt=str(raw_action.get("prompt", "")),
            timeout=timeout,
        )
        hooks.append(
            Hook(
                id=str(entry.get("id") or f"{event}_{index}"),
                event=str(event),
                action=action,
                condition=condition,
                reject=reject,
                once=bool(entry.get("once", False)),
                async_exec=async_exec,
            )
        )
    return hooks


def _identify(entry: dict[str, Any], index: int) -> str:
    hook_id = entry.get("id", "")
    return f"hook {hook_id!r}" if hook_id else f"hook #{index + 1}"
