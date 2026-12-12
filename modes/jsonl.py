from __future__ import annotations

import json
import sys
from typing import Any

from bigcode.engine.gateway import serialize_agent_event
from bigcode.ui.prompt import prompt_output


async def run_jsonl(session: Any, prompt: str) -> None:
    # Scope prompts to this turn, including input workers, without redirecting global stdout.
    token = prompt_output.set(sys.stderr)
    try:
        async for event in session.run_turn_stream(prompt):
            payload = json.dumps(serialize_agent_event(event), ensure_ascii=False, sort_keys=True)
            sys.stdout.write(payload + "\n")
            sys.stdout.flush()
    finally:
        prompt_output.reset(token)
