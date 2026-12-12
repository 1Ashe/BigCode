from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from bigcode.coding.ports import FileReader

from .models import SkillDefinition

VALID_NAME_RE = re.compile(r"^[a-z][a-z0-9\-]*$")
VALID_MODES = {"inline", "fork"}
VALID_CONTEXTS = {"full", "recent", "none"}

try:
    import yaml
except Exception:
    yaml = None


class SkillParseError(Exception):
    pass


def parse_skill_file(
    path: Path,
    *,
    source: str,
    plugin_name: str | None = None,
    name_override: str | None = None,
    description_override: str | None = None,
    reader: FileReader,
) -> SkillDefinition:
    try:
        raw = reader.read_text(path)
    except OSError as exc:
        raise SkillParseError(f"Cannot read skill file {path}: {exc}") from exc

    meta, body = parse_frontmatter(raw)
    _validate_meta(meta, str(path), name_override=name_override, description_override=description_override)

    name = name_override or str(meta["name"])
    description = description_override or str(meta["description"])
    allowed_tools = _string_list(meta.get("allowedTools"))
    mode = str(meta.get("mode", "inline"))
    context = str(meta.get("context", "full"))
    model = str(meta["model"]) if meta.get("model") else None
    root = reader.resolve(path.parent, strict=True)
    skill_md = reader.resolve(path, strict=True)
    resources = [
        str(item.relative_to(root))
        for item in reader.glob(root, "**/*")
        if reader.is_file(item) and item.name != "SKILL.md" and _safe_child(root, item, reader)
    ][:200]

    return SkillDefinition(
        name=name,
        root=root,
        skill_md=skill_md,
        description=description,
        prompt_body=body,
        allowed_tools=allowed_tools,
        mode=mode,
        context=context,
        model=model,
        is_directory=True,
        resources=resources,
        source=source,
        plugin_name=plugin_name,
    )


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    stripped = raw.lstrip()
    if not stripped.startswith("---"):
        raise SkillParseError("Missing YAML frontmatter (must start with ---)")

    lines = stripped.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillParseError("Missing YAML frontmatter (must start with ---)")

    end_index = None
    for idx, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end_index = idx
            break
    if end_index is None:
        raise SkillParseError("Unclosed YAML frontmatter (missing closing ---)")

    yaml_block = "\n".join(lines[1:end_index])
    body = "\n".join(lines[end_index + 1 :]).lstrip("\n")
    meta = _load_yaml_mapping(yaml_block)
    if not isinstance(meta, dict):
        raise SkillParseError("Frontmatter must be a YAML mapping")
    return meta, body


def _validate_meta(
    meta: dict[str, Any],
    source: str,
    *,
    name_override: str | None = None,
    description_override: str | None = None,
) -> None:
    if "name" not in meta and not name_override:
        raise SkillParseError(f"Missing required field 'name' in {source}")

    name = name_override or meta.get("name")
    if not isinstance(name, str) or not VALID_NAME_RE.match(name):
        raise SkillParseError(
            f"invalid skill name '{name}' in {source}: must be lowercase letters, digits, and hyphens, starting with a letter"
        )

    if "description" not in meta and not description_override:
        raise SkillParseError(f"Missing required field 'description' in {source}")

    description = description_override or meta.get("description")
    if not isinstance(description, str) or not description.strip():
        raise SkillParseError(f"Invalid description in {source}: must be a non-empty string")

    mode = meta.get("mode", "inline")
    if mode not in VALID_MODES:
        raise SkillParseError(f"Invalid mode '{mode}' in {source}: must be one of {sorted(VALID_MODES)}")

    context = meta.get("context", "full")
    if context not in VALID_CONTEXTS:
        raise SkillParseError(f"Invalid context '{context}' in {source}: must be one of {sorted(VALID_CONTEXTS)}")

    allowed = meta.get("allowedTools", [])
    if allowed is None:
        allowed = []
    if not isinstance(allowed, list) or any(not isinstance(item, str) or not item.strip() for item in allowed):
        raise SkillParseError(f"Invalid allowedTools in {source}: must be a list of non-empty strings")

    model = meta.get("model")
    if model is not None and not isinstance(model, str):
        raise SkillParseError(f"Invalid model in {source}: must be a string")


def _load_yaml_mapping(text: str) -> dict[str, Any]:
    if yaml is not None:
        try:
            value = yaml.safe_load(text)
        except Exception as exc:
            raise SkillParseError(f"Invalid YAML in frontmatter: {exc}") from exc
        if not isinstance(value, dict):
            raise SkillParseError("Frontmatter must be a YAML mapping")
        return value
    return _fallback_yaml_mapping(text)


def _fallback_yaml_mapping(text: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        raw = lines[index]
        if not raw.strip():
            index += 1
            continue
        if raw.startswith(" ") or raw.startswith("\t"):
            raise SkillParseError("Invalid YAML indentation in frontmatter")
        if ":" not in raw:
            raise SkillParseError(f"Invalid YAML line in frontmatter: {raw}")
        key, value = raw.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise SkillParseError("Invalid YAML key in frontmatter")
        if value == "":
            items: list[str] = []
            index += 1
            while index < len(lines):
                nested = lines[index]
                stripped = nested.strip()
                if not stripped:
                    index += 1
                    continue
                if not nested.startswith(("  -", "\t-")):
                    break
                items.append(_parse_scalar(stripped[1:].strip()))
                index += 1
            result[key] = items
            continue
        result[key] = _parse_scalar(value)
        index += 1
    return result


def _parse_scalar(value: str) -> Any:
    if value in {"true", "True"}:
        return True
    if value in {"false", "False"}:
        return False
    if value in {"null", "None", "~"}:
        return None
    if value.startswith(('"', "'")) and value.endswith(('"', "'")):
        try:
            return ast.literal_eval(value)
        except Exception:
            return value[1:-1]
    if value.startswith("[") and value.endswith("]"):
        try:
            parsed = ast.literal_eval(value)
        except Exception as exc:
            raise SkillParseError(f"Invalid YAML list literal: {value}") from exc
        if not isinstance(parsed, list):
            raise SkillParseError(f"Invalid YAML list literal: {value}")
        return parsed
    return value


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str) and item.strip()]


def substitute_arguments(prompt_body: str, args: str) -> str:
    trimmed = args.strip()
    if "$ARGUMENTS" in prompt_body:
        return prompt_body.replace("$ARGUMENTS", args)
    if not trimmed:
        return prompt_body
    suffix = f"\n\n## Skill Arguments\n{trimmed}"
    if prompt_body.endswith("\n"):
        return prompt_body.rstrip("\n") + suffix
    return prompt_body + suffix


def _safe_child(root: Path, path: Path, reader: FileReader) -> bool:
    try:
        reader.resolve(path, strict=True).relative_to(root)
        return True
    except Exception:
        return False
