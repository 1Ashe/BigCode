from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from bigcode.ui import BigCodeStreamRenderer


def load_teammate_prompt() -> str:
    prompt_path = os.environ.get("BIGCODE_TEAM_PROMPT_FILE", "").strip()
    if not prompt_path:
        return ""
    path = Path(prompt_path)
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    return content


async def run_teammate_loop(session: Any, prompt: str, renderer: BigCodeStreamRenderer) -> None:
    manager = session.team_manager
    team_name = session.team_name or ""
    mailbox = manager.get_mailbox(team_name)
    team = manager.get_team(team_name)
    if mailbox is None or team is None:
        async for event in session.run_turn_stream(prompt):
            renderer.handle(event)
        return
    try:
        while True:
            async for event in session.run_turn_stream(prompt):
                renderer.handle(event)
            if session.teammate_name:
                manager.set_member_idle(team_name, session.teammate_name)
            while True:
                await asyncio.sleep(0.5)
                queued = mailbox.consume(session.session_id)
                if queued:
                    break
            if any(item.message_type == "shutdown_request" for item in queued):
                return
            parts = [f'<team-mailbox team="{session.team_name}" teammate="{session.teammate_name}">']
            for item in queued:
                parts.append(f'from={item.from_agent} type={item.message_type} summary="{item.summary}": {item.content}')
            parts.append("</team-mailbox>")
            reminder = "\n".join(parts)
            prompt = f"{queued[-1].content}\n\n{reminder}" if queued[-1].content else reminder
            if session.teammate_name:
                manager.mark_member_active(team_name, session.teammate_name)
    finally:
        manager.on_teammate_completed(session.session_id)
