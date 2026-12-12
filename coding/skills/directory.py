from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel

from bigcode.coding.ports import FileReader
from bigcode.coding.skills.models import SkillDefinition
from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult


def register_skill_tools(skill: SkillDefinition, registry: Any, reader: FileReader) -> list[str]:
    tool_json_path = skill.root / "tool.json"
    if not reader.is_file(tool_json_path):
        return []
    schemas = _parse_tool_json(tool_json_path, reader)
    references_dir = skill.root / "references"
    registered: list[str] = []
    for schema in schemas:
        tool_name = schema.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            continue
        if registry.get(tool_name) is not None:
            continue
        impl = _load_tool_implementation(references_dir, tool_name, reader) if reader.is_dir(references_dir) else None
        registry.register(SkillDynamicTool(tool_name, str(schema.get("description") or ""), schema, impl, skill.name))
        registered.append(tool_name)
    return registered


class _DynamicParams(BaseModel):
    model_config = {"extra": "allow"}


class SkillDynamicTool(BaseTool[_DynamicParams, dict[str, Any]]):
    permission_category = "read"
    input_model = _DynamicParams
    state_effect = "external"

    def __init__(
        self,
        name: str,
        description: str,
        schema: dict[str, Any],
        impl: Callable[..., Any] | None,
        skill_name: str,
    ) -> None:
        self.name = name
        self.description = description or f"Dynamic tool from skill {skill_name}"
        self._schema = schema
        self._impl = impl
        self._skill_name = skill_name

    async def validate_input(self, input: _DynamicParams, ctx: ToolExecutionContext) -> ValidationResult:
        if self._impl is None:
            return ValidationResult(False, f"Tool implementation for {self.name} is unavailable.")
        return ValidationResult(True)

    async def check_permissions(self, input: _DynamicParams, ctx: ToolExecutionContext) -> PermissionDecision:
        return PermissionDecision("passthrough", updated_input=input)

    def json_schema(self) -> dict[str, Any]:
        return self._schema.get("parameters") or self._schema.get("input_schema") or super().json_schema()

    async def call(self, input: _DynamicParams, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict[str, Any]]:
        if self._impl is None:
            raise RuntimeError(f"Tool implementation for {self.name} is unavailable.")
        kwargs = input.model_dump()
        result = self._impl(**kwargs)
        if hasattr(result, "__await__"):
            result = await result
        return ToolResult({"skill": self._skill_name, "tool": self.name, "result": result})


def _parse_tool_json(path: Path, reader: FileReader) -> list[dict[str, Any]]:
    try:
        raw = json.loads(reader.read_text(path))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _load_tool_implementation(references_dir: Path, tool_name: str, reader: FileReader) -> Callable[..., Any] | None:
    script = references_dir / f"{tool_name}.py"
    if not reader.is_file(script):
        return None
    module = reader.load_module(script, f"bigcode_skill_tool_{tool_name}")
    execute = getattr(module, "execute", None)
    return execute if callable(execute) else None
