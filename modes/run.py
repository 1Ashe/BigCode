from __future__ import annotations

from typing import Any

from bigcode.ui import BigCodeStreamRenderer, BigCodeTUI

from .jsonl import run_jsonl
from .teammate import run_teammate_loop


async def run_once(session: Any, prompt: str, *, event_stream: str = "off") -> None:
    try:
        await session.start()
        if event_stream == "jsonl":
            await run_jsonl(session, prompt)
            return
        renderer = BigCodeStreamRenderer(BigCodeTUI(enabled=True))
        try:
            if session.team_role == "teammate":
                await run_teammate_loop(session, prompt, renderer)
            else:
                async for event in session.run_turn_stream(prompt):
                    renderer.handle(event)
        finally:
            renderer.close()
    finally:
        await session.shutdown()
