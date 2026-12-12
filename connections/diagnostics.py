"""A minimal request that checks a model provider accepts traffic."""
from __future__ import annotations

import os
from typing import Any

import httpx

from bigcode.models.client import has_auth_header
from bigcode.models.types import ResolvedModel


async def probe_provider(model: ResolvedModel, *, timeout: float = 10.0, env: dict[str, str] | None = None) -> dict[str, Any]:
    env = env or os.environ
    api_key = env.get(model.api_key_env or "")
    headers = dict(model.default_headers)
    if model.protocol == "anthropic":
        headers.setdefault("anthropic-version", "2023-06-01")
        if api_key:
            headers["x-api-key"] = api_key
    elif model.protocol == "openai":
        if api_key and not has_auth_header(headers):
            headers["authorization"] = f"Bearer {api_key}"
    else:
        raise RuntimeError(f"unsupported protocol {model.protocol!r}")
    headers.update(model.default_headers)
    if model.api_key_env and not api_key and not has_auth_header(headers):
        raise RuntimeError(f"missing API key environment variable {model.api_key_env}")

    if model.protocol == "openai":
        url = f"{model.base_url.rstrip('/')}/responses"
        payload = {"model": model.model_id, "input": "ping", "max_output_tokens": 1}
    else:
        url = f"{model.base_url.rstrip('/')}/messages"
        payload = {
            "model": model.model_id,
            "system": "BigCode doctor probe.",
            "messages": [{"role": "user", "content": [{"type": "text", "text": "ping"}]}],
            "max_tokens": 1,
        }
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError("provider response was not valid JSON") from exc
    return data if isinstance(data, dict) else {"response": data}
