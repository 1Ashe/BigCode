from __future__ import annotations

import re
from typing import Any

from bigcode.models.messages import ApiMessage, AssistantMessage, text_from_blocks
from bigcode.engine.loop import stream_assistant


async def summarize_context(session, compact_type: str, content: str) -> str:
    if compact_type == "collapse":
        instruction = (
            "Create a concise context-collapse summary. Preserve user intent, active goals, "
            "tool calls and results that still matter, file paths and edits, exact relevant "
            "errors, decisions, current state, and pending work."
        )
    else:
        instruction = (
            "You are summarizing a conversation that has exceeded the context window. "
            "Your summary will become the ONLY context the model has about the earlier conversation.\n\n"
            "Generate your response in TWO phases:\n\n"
            "Phase 1 — <analysis>\n"
            "Think through the conversation systematically. Identify:\n"
            "- What the user is trying to accomplish\n"
            "- Key technical decisions and their rationale\n"
            "- Files touched and why\n"
            "- Errors encountered and root causes\n"
            "- What has been completed vs. what remains\n"
            "- The user's explicit preferences and constraints\n\n"
            "Phase 2 — <summary>\n"
            "Based on your analysis, produce a structured summary with these 9 sections:\n\n"
            "1. Primary Request and Intent\n"
            "   What the user wants to achieve. Be specific.\n\n"
            "2. Key Technical Concepts\n"
            "   Important technologies, patterns, libraries, or architectural decisions discussed.\n\n"
            "3. Files and Code Sections\n"
            "   List every file path mentioned. Include key code snippets, function signatures, "
            "or configuration values that were read or modified.\n\n"
            "4. Errors and Fixes\n"
            "   Every error encountered, its root cause, and how it was resolved. Preserve exact "
            "error messages when available.\n\n"
            "5. Problem-Solving Approach\n"
            "   The reasoning and methodology used to tackle the problem.\n\n"
            "6. All User Messages\n"
            "   Preserve the user's original words whenever possible. Verbatim quotes are preferred "
            "over paraphrasing — the user's exact phrasing conveys intent, preferences, and tone "
            "that summarization loses. If space is limited, prioritize recent messages.\n\n"
            "7. Pending Tasks\n"
            "   What has NOT been done yet. Explicit TODOs, unfinished work, or deferred decisions.\n\n"
            "8. Current Work\n"
            "   The most detailed section. What was being done in the most recent turns — active "
            "tool calls, in-progress edits, recent decisions, and the immediate next step.\n\n"
            "9. Possible Next Steps\n"
            "   What the model should consider doing next when the conversation resumes.\n\n"
            "Output format:\n"
            "<analysis>\n"
            "... (your internal analysis — this will be discarded)\n"
            "</analysis>\n\n"
            "<summary>\n"
            "... (the 9-section summary — this will be kept)\n"
            "</summary>"
        )
    messages: list[Any]
    if session.model.protocol == "openai":
        messages = [{"role": "user", "content": content}]
    else:
        messages = [ApiMessage(role="user", content=[{"type": "text", "text": content}])]
    assistant: AssistantMessage | None = None
    async for item in stream_assistant(session.session_id, session.model_request(instruction, messages, [])):
        if isinstance(item, AssistantMessage):
            assistant = item
    if assistant is None:
        return ""
    full_text = text_from_blocks(assistant.content).strip()
    if compact_type == "auto":
        match = re.search(r"<summary>(.*?)</summary>", full_text, re.DOTALL)
        if match:
            return match.group(1).strip()
    return full_text
