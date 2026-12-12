from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import ToolExecutionContext


@dataclass(frozen=True)
class _ShellCommandParts:

    segments: list[str]
    separators: list[str]
    is_complex: bool = False


_SENSITIVE_FIELD_RE = re.compile(r"(api[_-]?key|token|password|secret|authorization|credential)", re.IGNORECASE)
_MAX_INLINE_CHARS = 180


def _format_permission_prompt(tool_name: str, message: str, input_model: Any, ctx: ToolExecutionContext) -> str:
    data = input_model.model_dump() if hasattr(input_model, "model_dump") else {}
    summary = _permission_summary(tool_name, data, ctx)
    if message:
        return f"\n{summary}\n{message}\nApprove? Type yes/y to allow, no/n or Enter to deny: "
    return f"\n{summary}\nApprove? Type yes/y to allow, no/n or Enter to deny: "


def _permission_approval_lines(tool_name: str, data: dict[str, Any], ctx: ToolExecutionContext) -> list[str]:
    if tool_name == "Bash":
        command = str(data.get("command") or "").strip()
        parsed = _split_shell_command(command)
        if command and not parsed.is_complex and parsed.segments:
            return [f"Approve Bash: {_simple_bash_action(segment, ctx)} ?" for segment in parsed.segments]
        return [f"Approve Bash: {_inline_preview(command or '(empty)')} ?"]
    if tool_name == "Write":
        return [f"Approve Write: {_short_path(data.get('file_path'), ctx)} ?"]
    if tool_name == "Edit":
        return [f"Approve Edit: {_short_path(data.get('file_path'), ctx)} ?"]
    if tool_name == "WebFetch":
        return [f"Approve WebFetch: {_inline_preview(data.get('url') or '(missing)')} ?"]
    if tool_name == "WebSearch":
        return [f"Approve WebSearch: {_inline_preview(data.get('query') or '(empty)')} ?"]
    if tool_name == "Agent":
        subagent_type = data.get("subagent_type") or "fork"
        return [f"Approve Agent: {subagent_type} ?"]
    path_value = data.get("file_path") or data.get("path")
    if path_value:
        return [f"Approve {tool_name}: {_short_path(path_value, ctx)} ?"]
    if data.get("command"):
        return [f"Approve {tool_name}: {_inline_preview(data['command'])} ?"]
    return [f"Approve {tool_name} ?"]


def _permission_summary(tool_name: str, data: dict[str, Any], ctx: ToolExecutionContext) -> str:
    if tool_name == "Bash":
        return _bash_permission_summary(str(data.get("command") or ""), ctx)

    if tool_name == "Write":
        content = str(data.get("content") or "")
        return f"需要写入文件：{_short_path(data.get('file_path'), ctx)}（{len(content)} 字符，{_line_count(content)} 行）"

    if tool_name == "Edit":
        scope = "全部匹配" if data.get("replace_all") else "首个匹配"
        return f"需要修改文件：{_short_path(data.get('file_path'), ctx)}（替换{scope}）"

    if tool_name == "WebFetch":
        return f"需要访问网页：{_inline_preview(data.get('url') or '(missing)')}"

    if tool_name == "WebSearch":
        return f"需要联网搜索：{_inline_preview(data.get('query') or '(empty)')}"

    if tool_name.startswith("External"):
        return _external_permission_summary(tool_name, data)

    if tool_name == "Agent":
        subagent_type = data.get("subagent_type") or "fork"
        background = bool(data.get("background") or data.get("run_in_background"))
        description = data.get("description") or data.get("prompt") or ""
        mode = "后台" if background else "同步"
        detail = f"：{_inline_preview(description)}" if description else ""
        return f"需要{mode}启动子代理 {subagent_type}{detail}"

    path_value = data.get("file_path") or data.get("path")
    if path_value:
        return f"需要使用 {tool_name} 处理路径：{_short_path(path_value, ctx)}"
    if data.get("url"):
        return f"需要使用 {tool_name} 访问：{_inline_preview(data['url'])}"
    if data.get("command"):
        return f"需要使用 {tool_name} 执行：{_inline_preview(data['command'])}"
    if data:
        return f"需要使用 {tool_name}：{_safe_inline_json(data)}"
    return f"需要使用 {tool_name}"


def _bash_permission_summary(command: str, ctx: ToolExecutionContext) -> str:
    command = command.strip()
    if not command:
        return "需要执行空命令"
    parsed = _split_shell_command(command)
    if parsed.is_complex:
        return f"需要执行复杂 shell 命令：{_inline_preview(command)}"
    if len(parsed.segments) > 1:
        actions = [_simple_bash_action(segment, ctx) for segment in parsed.segments]
        shown = "；".join(actions[:2])
        if len(actions) > 2:
            shown = f"{shown}；等 {len(actions)} 条命令"
        return f"需要执行 {len(actions)} 条 shell 命令：{shown}"
    if not parsed.segments:
        return "需要执行空命令"
    return f"需要{_simple_bash_action(parsed.segments[0], ctx)}"


def _simple_bash_action(segment: str, ctx: ToolExecutionContext) -> str:
    try:
        parts = shlex.split(segment)
    except ValueError:
        return f"执行命令：{_inline_preview(segment)}"
    if not parts:
        return "执行空命令"
    program = Path(parts[0]).name
    targets = _shell_targets(parts[1:])
    if program == "rm" and targets:
        return f"删除{_target_count_label(targets)}：{_format_targets(targets, ctx)}"
    if program == "mkdir" and targets:
        return f"创建目录：{_format_targets(targets, ctx)}"
    if program == "touch" and targets:
        return f"创建或更新时间戳：{_format_targets(targets, ctx)}"
    if program == "mv" and len(targets) >= 2:
        return f"移动/重命名：{_short_shell_path(targets[0], ctx)} -> {_short_shell_path(targets[-1], ctx)}"
    if program == "cp" and len(targets) >= 2:
        return f"复制：{_short_shell_path(targets[0], ctx)} -> {_short_shell_path(targets[-1], ctx)}"
    if program == "chmod" and targets:
        return f"修改权限：{_format_targets(targets[1:] or targets, ctx)}"
    if program == "chown" and targets:
        return f"修改所有者：{_format_targets(targets[1:] or targets, ctx)}"
    if program == "ls":
        ls_targets = _shell_targets(parts[1:], options_with_values={"--sort", "--time", "--format"})
        return f"查看目录：{_format_targets(ls_targets, ctx) if ls_targets else _short_path('.', ctx)}"
    if program == "cat":
        cat_targets = _shell_targets(parts[1:])
        if cat_targets:
            return f"查看文件：{_format_targets(cat_targets, ctx)}"
    if program == "head":
        head_targets = _shell_targets(parts[1:], options_with_values={"-n", "-c", "--lines", "--bytes"})
        if head_targets:
            return f"查看文件开头：{_format_targets(head_targets, ctx)}"
    if program == "tail":
        tail_targets = _shell_targets(parts[1:], options_with_values={"-n", "-c", "--lines", "--bytes"})
        if tail_targets:
            return f"查看文件末尾：{_format_targets(tail_targets, ctx)}"
    if program in {"grep", "rg"}:
        return f"搜索文本：{_inline_preview(segment)}"
    if program == "find":
        return f"查找文件：{_inline_preview(segment)}"
    if program == "git":
        return _git_bash_action(parts, segment)
    return f"执行命令：{_inline_preview(segment)}"


def _split_shell_command(command: str) -> _ShellCommandParts:
    segments: list[str] = []
    separators: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escaped = False
    is_complex = False
    i = 0
    while i < len(command):
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and quote != "'":
            buf.append(ch)
            escaped = True
            i += 1
            continue
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
            i += 1
            continue
        two = command[i : i + 2]
        if two in {"&&", "||"}:
            _flush_shell_segment(buf, segments)
            separators.append(two)
            i += 2
            continue
        if ch in {";", "\n", "|"}:
            _flush_shell_segment(buf, segments)
            separators.append(ch)
            if ch == "|":
                is_complex = True
            i += 1
            continue
        if ch in {">", "<", "`", "*", "?"}:
            is_complex = True
        if ch == "$" and command[i : i + 2] == "$(":
            is_complex = True
        buf.append(ch)
        i += 1
    if quote or escaped:
        is_complex = True
    _flush_shell_segment(buf, segments)
    return _ShellCommandParts([segment for segment in segments if segment], separators, is_complex)


def _flush_shell_segment(buf: list[str], segments: list[str]) -> None:
    segment = "".join(buf).strip()
    if segment:
        segments.append(segment)
    buf.clear()


def _git_bash_action(parts: list[str], segment: str) -> str:
    if len(parts) < 2:
        return "执行 Git 命令：git"
    sub = parts[1]
    if sub == "status":
        return "查看 Git 状态"
    if sub == "diff":
        return f"查看 Git 差异：{_inline_preview(segment)}"
    if sub in {"log", "show"}:
        return f"查看 Git 历史：{_inline_preview(segment)}"
    if sub in {"grep", "ls-files", "rev-parse", "branch"}:
        return f"查看 Git 信息：{_inline_preview(segment)}"
    return f"执行 Git 命令：{_inline_preview(segment)}"


def _external_permission_summary(tool_name: str, data: dict[str, Any]) -> str:
    return f"需要使用 {tool_name}"


def _shell_targets(parts: list[str], *, options_with_values: set[str] | None = None) -> list[str]:
    options_with_values = options_with_values or set()
    targets: list[str] = []
    option_mode = True
    skip_next = False
    for part in parts:
        if skip_next:
            skip_next = False
            continue
        if option_mode and part == "--":
            option_mode = False
            continue
        if option_mode and part.startswith("-"):
            option_name = part.split("=", 1)[0]
            if option_name in options_with_values and "=" not in part:
                skip_next = True
            continue
        targets.append(part)
    return targets


def _target_count_label(targets: list[str]) -> str:
    return "文件/路径" if len(targets) == 1 else f" {len(targets)} 个文件/路径"


def _format_targets(targets: list[str], ctx: ToolExecutionContext) -> str:
    shown = [_short_shell_path(target, ctx) for target in targets[:3]]
    suffix = f" 等 {len(targets)} 项" if len(targets) > 3 else ""
    return _inline_preview(", ".join(shown) + suffix)


def _short_shell_path(value: Any, ctx: ToolExecutionContext) -> str:
    text = str(value)
    if any(marker in text for marker in ("*", "?", "$", "`", "~")):
        return _inline_preview(text, max_chars=120)
    return _short_path(text, ctx)


def _short_path(value: Any, ctx: ToolExecutionContext) -> str:
    return _inline_preview(_display_path(value, ctx), max_chars=140)


def _display_path(value: Any, ctx: ToolExecutionContext) -> str:
    if value is None:
        return "(missing)"
    path = str(value)
    try:
        candidate = ctx.cwd / path
        if not candidate.is_absolute():
            candidate = ctx.cwd / path
        return str(candidate.resolve(strict=False))
    except Exception:
        return path


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _inline_preview(value: Any, *, max_chars: int = _MAX_INLINE_CHARS) -> str:
    text = _redact_inline(str(value))
    text = " ".join(text.split())
    if not text:
        return "(empty)"
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3].rstrip() + "..."


def _safe_inline_json(value: Any) -> str:
    safe_value = _sanitize_for_prompt(value)
    return _inline_preview(json.dumps(safe_value, ensure_ascii=False, sort_keys=True))


def _sanitize_for_prompt(value: Any, *, key: str = "") -> Any:
    if key and _SENSITIVE_FIELD_RE.search(key):
        return "<redacted>"
    if isinstance(value, dict):
        return {str(k): _sanitize_for_prompt(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_for_prompt(item) for item in value[:20]]
    if isinstance(value, tuple):
        return [_sanitize_for_prompt(item) for item in value[:20]]
    if isinstance(value, str):
        return _inline_preview(value, max_chars=120)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _inline_preview(str(value), max_chars=120)


def _redact_inline(text: str) -> str:
    return re.sub(r"(?i)(api[_-]?key|token|password|secret|authorization)=([^\s]+)", r"\1=<redacted>", text)
