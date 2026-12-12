from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from bigcode.coding.context.messages import AssistantMessage, MessageBase, TextBlock, ToolUseBlock, UserMessage, text_from_blocks


USER_MEMORY_TYPES = {"user", "feedback"}
PROJECT_MEMORY_TYPES = {"project", "reference"}
ALL_MEMORY_TYPES = USER_MEMORY_TYPES | PROJECT_MEMORY_TYPES
INDEX_FILENAME = "MEMORY.md"
MAX_INDEX_LINES = 200
MAX_INDEX_CHARS = 25_000


MEMORY_EXTRACTION_SYSTEM = (
    "You are a conservative BigCode long-term memory extraction helper. "
    "Output strict JSON only. Do not call tools."
)

MEMORY_EXTRACTION_PROMPT = """\
你是 BigCode 的长期记忆提取助手。请分析“已有记忆清单”和“最近对话”，只提取未来会话仍然有用、稳定、明确的信息。

你的任务是决定是否 create / update / delete 记忆文件。请非常保守：不确定就不要记。

记忆类型：
- user: 用户长期个人偏好、编码风格、沟通方式、语言偏好、工作流偏好。
- feedback: 用户明确纠正过的错误，以及以后应采用的正确做法。
- project: 当前仓库的稳定项目事实，例如技术栈、目录职责、测试命令、部署方式、架构约定。
- reference: 用户提供或明确确认以后有用的外部链接、文档、资料来源。

应该记录：
- 用户明确表达的长期偏好，例如“以后都用中文回答”“测试优先跑 pytest”。
- 用户纠正助手的做法，例如“不要直接重写这个文件，应该走 transcript replay”。
- 已验证或用户明确说明的项目事实，例如“项目使用 JSONL transcript 作为事实源”。
- 以后可复用的外部资料链接或规范。

不要记录：
- 一次性的当前任务、临时计划、当前进度、待办、命令输出、工具调用过程。
- 助手自己的猜测、未验证推断、临时错误、失败重试过程。
- 只对当前会话有用的信息，例如“刚才运行了某个测试”“某个临时文件路径”。
- 已有记忆中相同或近似含义的信息。
- 空泛内容、占位符、模板化描述、没有具体事实的条目。

去重和更新规则：
- 如果已有记忆清单中存在相同含义或同一主题的记忆，优先 update，并复用已有的 name。
- 只有全新且长期有用的信息才 create。
- 只有用户明确说明旧记忆错误、过期、废弃或不要再使用时，才 delete。
- delete 时 body 可以为空字符串。
- name 必须是稳定英文 slug，简短、可复用，例如 "prefer-chinese-replies"。
- title 要短；description 用一句话说明索引用途。
- body 写 Markdown，内容必须具体、可执行；必要时说明适用范围和依据。

如果没有值得长期记忆的内容，返回：
{"actions":[]}

严格只返回 JSON，不要输出 Markdown、解释或额外文字：
{
  "actions": [
    {
      "action": "create" | "update" | "delete",
      "type": "user" | "feedback" | "project" | "reference",
      "name": "stable-slug",
      "title": "short index title",
      "description": "one sentence",
      "body": "Markdown body for create/update; empty string is allowed for delete"
    }
  ]
}
"""


@dataclass(frozen=True)
class MemoryEntry:
    name: str
    type: str
    title: str
    description: str
    body: str
    path: Path


class MemoryStore(Protocol):
    """The user's and the project's memory files; the session supplies the implementation."""

    def load_index_for_prompt(self) -> str: ...
    def memory_inventory(self) -> str: ...
    def apply_actions(self, actions: list[dict[str, Any]]) -> None: ...


class MemoryManager:
    """Turns finished conversation into memory actions and hands them to the store."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self._last_extraction_index = 0

    def load_index_for_prompt(self) -> str:
        return self.store.load_index_for_prompt()

    async def extract(self, *, client: Any, protocol: str, messages: list[MessageBase]) -> None:
        recent = messages[self._last_extraction_index :]
        self._last_extraction_index = len(messages)
        conversation = _recent_conversation_text(recent)
        if not conversation:
            return

        prompt = (
            f"{MEMORY_EXTRACTION_PROMPT}\n\n"
            "## Existing Memories\n"
            f"{self.store.memory_inventory() or '(empty)'}\n\n"
            "## Recent Conversation\n"
            f"{conversation}\n"
        )
        collected = ""
        try:
            async for event in client.stream(
                MEMORY_EXTRACTION_SYSTEM,
                _prompt_messages(protocol, prompt),
                [],
            ):
                text = getattr(event, "text", None)
                if isinstance(text, str):
                    collected += text
        except Exception:
            return

        actions = _parse_actions(collected)
        if not actions:
            return
        self.store.apply_actions(actions)


def schedule_memory_extraction(manager: MemoryManager | None, *, client_factory: Any, protocol: str, messages: list[MessageBase]) -> asyncio.Task[None] | None:
    if manager is None:
        return None

    async def _run() -> None:
        await manager.extract(client=client_factory(), protocol=protocol, messages=list(messages))

    return asyncio.create_task(_run())


def _prompt_messages(protocol: str, prompt: str) -> list[Any]:
    if protocol == "openai":
        return [{"role": "user", "content": prompt}]
    from bigcode.coding.context.messages import ApiMessage

    return [ApiMessage(role="user", content=[{"type": "text", "text": prompt}])]


def _recent_conversation_text(messages: list[MessageBase]) -> str:
    lines: list[str] = []
    for message in messages:
        if isinstance(message, UserMessage):
            text_parts = [block.text for block in message.content if isinstance(block, TextBlock)]
            if text_parts and not message.is_meta:
                lines.append("User: " + "\n".join(text_parts).strip())
        elif isinstance(message, AssistantMessage):
            text = text_from_blocks(message.content).strip()
            tool_names = [block.name for block in message.content if isinstance(block, ToolUseBlock)]
            if text:
                lines.append("Assistant: " + text)
            if tool_names:
                lines.append("Assistant tools: " + ", ".join(tool_names))
    return "\n\n".join(line for line in lines if line.strip())


def _parse_actions(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    if not text:
        return []
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        text = match.group(0)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    actions = data.get("actions") if isinstance(data, dict) else None
    if not isinstance(actions, list):
        return []
    return [item for item in actions if isinstance(item, dict)]


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    raw = text[4:end]
    body = text[end + 5 :]
    meta: dict[str, str] = {}
    for line in raw.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip().strip('"')
    return meta, body


def render_memory_file(name: str, typ: str, title: str, description: str, body: str) -> str:
    return (
        "---\n"
        f"name: {name}\n"
        f"title: {_yaml_scalar(title)}\n"
        f"description: {_yaml_scalar(description)}\n"
        f"type: {typ}\n"
        "---\n\n"
        f"{body.strip()}\n"
    )


def _yaml_scalar(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def title_from_description(description: str, fallback: str) -> str:
    if not description:
        return fallback
    title = description.strip().splitlines()[0]
    return title[:80]


def truncate_index(content: str) -> str:
    lines = content.splitlines()
    truncated = False
    if len(lines) > MAX_INDEX_LINES:
        lines = lines[:MAX_INDEX_LINES]
        truncated = True
    content = "\n".join(lines)
    if len(content.encode("utf-8")) > MAX_INDEX_CHARS:
        raw = content.encode("utf-8")[:MAX_INDEX_CHARS]
        content = raw.decode("utf-8", errors="ignore")
        truncated = True
    if truncated:
        content = content.rstrip() + "\n\n[Long-term memory index truncated]"
    return content
