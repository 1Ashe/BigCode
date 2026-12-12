from __future__ import annotations

import copy

from bigcode.coding.context.messages import (
    AssistantMessage,
    MessageBase,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    text_from_blocks,
)

FORK_BOILERPLATE_TAG = "<fork_boilerplate>"

FORK_BOILERPLATE = f"""{FORK_BOILERPLATE_TAG}
You are a forked worker process. You are NOT the main Agent.
Rules (non-negotiable):
1. Do NOT fork again.
2. Do NOT chat, ask questions, or request confirmation.
3. Use tools directly: read files, search code, make edits.
4. Stay strictly within the scope of your assigned task.
5. Keep your final report under 500 words with this format:

Scope: [your assigned task]
Result: [completed/partial/failed + brief explanation]
Key files: [list of key file paths]
Files changed: [list of modified file paths]
Issues: [problems encountered, or None]
</fork_boilerplate>"""


class ForkError(Exception):
    pass


def build_forked_messages(
    messages: list[MessageBase],
    task: str,
) -> list[MessageBase]:
    for msg in messages:
        if isinstance(msg, UserMessage) and FORK_BOILERPLATE_TAG in text_from_blocks(msg.content):
            raise ForkError(
                "Cannot fork from a forked agent. "
                "Fork nesting is not allowed."
            )

    fork_messages = copy.deepcopy(messages)

    if fork_messages:
        last = fork_messages[-1]
        if isinstance(last, AssistantMessage):
            tool_uses = [b for b in last.content if isinstance(b, ToolUseBlock)]
            if tool_uses:
                existing_result_ids: set[str] = set()
                if len(fork_messages) >= 2:
                    prev = fork_messages[-1]
                    result_blocks = [b for b in getattr(prev, "content", []) if isinstance(b, ToolResultBlock)]
                    existing_result_ids = {tr.tool_use_id for tr in result_blocks}

                pending = [tu for tu in tool_uses if tu.id not in existing_result_ids]
                if pending:
                    placeholder_msg = UserMessage(
                        content=[
                            ToolResultBlock(
                                tool_use_id=tu.id,
                                content="interrupted",
                                is_error=False,
                            )
                            for tu in pending
                        ]
                    )
                    fork_messages.append(placeholder_msg)

    fork_messages.append(UserMessage(f"{FORK_BOILERPLATE}\n\nYour task:\n{task}"))
    return fork_messages
