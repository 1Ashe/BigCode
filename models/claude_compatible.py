from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

from .client import has_auth_header
from .messages import ApiMessage, AssistantMessage, TextBlock, ToolUseBlock
from .types import ResolvedModel


@dataclass
class ModelResponse:
    message: AssistantMessage
    raw: dict[str, Any]


class ClaudeCompatibleModelClient:
    def __init__(self, model: ResolvedModel) -> None:
        self.model = model

    async def complete(
        self,
        system_prompt: str | list[ApiMessage],
        messages: list[ApiMessage] | list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        if tools is None:
            api_messages = system_prompt
            tool_schemas = messages
            system = ""
        else:
            system = str(system_prompt)
            api_messages = messages
            tool_schemas = tools

        api_key = os.environ.get(self.model.api_key_env or "")
        headers = {"anthropic-version": "2023-06-01"}
        if api_key:
            headers["x-api-key"] = api_key
        headers.update(self.model.default_headers)
        if self.model.api_key_env and not api_key and not has_auth_header(headers):
            raise RuntimeError(
                f"Missing API key for model {self.model.ref}: set environment variable {self.model.api_key_env}."
            )

        url = f"{self.model.base_url.rstrip('/')}/messages"
        payload: dict[str, Any] = {
            "model": self.model.model_id,
            "system": system,
            "messages": [m.model_dump(exclude_none=True) for m in api_messages],
            "max_tokens": self.model.max_output_tokens or 4096,
        }
        if tool_schemas and self.model.capabilities.supports_tools:
            payload["tools"] = tool_schemas

        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text.strip()[:500]
            suffix = f": {detail}" if detail else ""
            raise RuntimeError(
                f"Model request failed for {self.model.ref}: HTTP {exc.response.status_code} from {url}{suffix}"
            ) from exc
        except httpx.RequestError as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            raise RuntimeError(f"Model request failed for {self.model.ref} at {url}: {detail}") from exc
        except ValueError as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            raise RuntimeError(f"Model response from {self.model.ref} was not valid JSON: {detail}") from exc

        blocks = []
        for block in data.get("content") or []:
            block_type = block.get("type")
            if block_type == "text":
                blocks.append(TextBlock(text=block.get("text") or ""))
            elif block_type == "tool_use":
                blocks.append(ToolUseBlock(id=block.get("id") or "", name=block.get("name") or "", input=block.get("input") or {}))
        assistant = AssistantMessage(
            blocks,
            model=self.model.ref,
            stop_reason=data.get("stop_reason"),
            usage=data.get("usage") or {},
        )
        return ModelResponse(message=assistant, raw=data)
