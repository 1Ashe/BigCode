from __future__ import annotations

from difflib import get_close_matches

from pydantic import BaseModel, Field

from bigcode.coding.tools.base import BaseTool, PermissionDecision, ToolExecutionContext, ToolResult, ValidationResult
from bigcode.coding.tools.permission_helpers import allow_with_mode_policy


class SkillLoadInput(BaseModel):
    name: str
    max_chars: int = Field(default=60000, ge=1, le=60000)


class SkillLoadTool(BaseTool[SkillLoadInput, dict]):
    name = "SkillLoad"
    description = (
        "Load a registered skill's SKILL.md and resource list. Use this when the environment or user indicates a "
        "skill is relevant to the task. After loading, follow the skill instructions and use SkillResourceRead "
        "for referenced resources. This reads external skill files and updates active skill context."
    )
    input_model = SkillLoadInput
    permission_category = "skill"
    state_effect = "external"
    max_result_chars = 60_000

    def is_enabled(self, ctx: ToolExecutionContext) -> bool:
        return ctx.skill_registry is not None

    def is_concurrency_safe(self, input: SkillLoadInput, ctx: ToolExecutionContext) -> bool:
        return True

    def is_read_only(self, input: SkillLoadInput, ctx: ToolExecutionContext) -> bool:
        return True

    async def validate_input(self, input: SkillLoadInput, ctx: ToolExecutionContext) -> ValidationResult:
        if not ctx.skill_registry:
            return ValidationResult(False, "Skill registry is not configured.")
        if not input.name.strip():
            return ValidationResult(False, "name must not be empty.")
        return ValidationResult(True)

    async def check_permissions(self, input: SkillLoadInput, ctx: ToolExecutionContext) -> PermissionDecision:
        return allow_with_mode_policy(self, input, ctx, "Registered skill access allowed.")

    async def call(self, input: SkillLoadInput, ctx: ToolExecutionContext, on_progress=None) -> ToolResult[dict]:
        if not ctx.skill_registry:
            raise RuntimeError("Skill registry is not configured.")
        skill = ctx.skill_registry.get(input.name)
        if not skill:
            candidates = [item.name for item in ctx.skill_registry.list()]
            matches = get_close_matches(input.name, candidates, n=3)
            hint = f" Did you mean: {', '.join(matches)}?" if matches else ""
            raise RuntimeError(f"Unknown skill: {input.name}.{hint}")
        max_chars = min(input.max_chars, self.max_result_chars)
        text = ctx.fs.read_text(skill.skill_md, errors="replace")
        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars] + "\n[truncated]"
        tools_registered: list[str] = []
        if ctx.services.load_skill is not None:
            tools_registered = ctx.services.load_skill(skill.name, skill.prompt_body)
        return ToolResult(
            {
                "name": skill.name,
                "content": text,
                "resources": skill.resources,
                "truncated": truncated,
                "mode": skill.mode,
                "context": skill.context,
                "allowed_tools": skill.allowed_tools,
                "tools_registered": tools_registered,
            }
        )
