from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ..errors import AuthenticationError, LLMError, NetworkError, RateLimitError
from ..types import ResolvedModel


def validate_credentials(model: ResolvedModel) -> None:
    if model.api_key_env and not os.environ.get(model.api_key_env):
        if not any(key.lower() in {"x-api-key", "authorization", "api-key"} for key in model.default_headers):
            raise AuthenticationError(
                f"Missing API key for model {model.ref}: set environment variable {model.api_key_env}."
            )


def sdk_options(model: ResolvedModel) -> dict[str, Any]:
    options: dict[str, Any] = {}
    api_key = os.environ.get(model.api_key_env or "")
    if api_key:
        options["api_key"] = api_key
    if model.base_url:
        options["base_url"] = model.base_url
    if model.default_headers:
        options["default_headers"] = model.default_headers
    return options


def _retry_after(error: Exception) -> float | None:
    headers = getattr(getattr(error, "response", None), "headers", None)
    if headers is None:
        return None
    try:
        return float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def _exception_chain(error: BaseException) -> str:
    """The SDK keeps its connection detail in ``__cause__``; keep the whole chain."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = str(current).strip()
        if text and text not in parts:
            parts.append(text)
        current = current.__cause__ or current.__context__
    return " <- ".join(parts) or error.__class__.__name__


@contextmanager
def sdk_errors(sdk: Any, model: ResolvedModel | None = None) -> Iterator[None]:
    if sdk is None:  # An injected client can run without its SDK installed.
        yield
        return
    try:
        yield
    except sdk.AuthenticationError as error:
        raise AuthenticationError(str(error), status_code=getattr(error, "status_code", 401)) from error
    except sdk.RateLimitError as error:
        raise RateLimitError(
            str(error), retry_after=_retry_after(error), status_code=getattr(error, "status_code", 429)
        ) from error
    except sdk.APIConnectionError as error:
        detail = _exception_chain(error)
        where = f" for {model.ref} at {model.base_url}" if model is not None else ""
        raise NetworkError(
            f"Could not connect to the model provider{where}: {detail}. "
            "Check the network, proxy or TLS certificate and retry."
        ) from error
    except sdk.APIStatusError as error:
        raise LLMError(str(error), status_code=error.status_code) from error
    except getattr(sdk, "OpenAIError", sdk.APIError) as error:
        raise LLMError(str(error)) from error


def decode_tool_input(raw: str, fallback: Any = None) -> dict[str, Any]:
    if not raw:
        return fallback if isinstance(fallback, dict) else {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}
    return value if isinstance(value, dict) else {"_value": value}


def message_to_dict(message: Any) -> dict[str, Any]:
    if hasattr(message, "model_dump"):
        return message.model_dump(exclude_none=True)
    return dict(message)
