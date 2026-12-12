from __future__ import annotations

from typing import Any

try:
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.panel import Panel
    from rich.rule import Rule
    from rich.text import Text
except ImportError:
    Console = None
    Markdown = None
    Panel = None
    Rule = None
    Text = None


class BigCodeTUI:

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.console = Console() if Console is not None else None

    def print(self, *objects: Any, end: str = "\n") -> None:
        if not self.enabled:
            return
        if self.console is not None:
            self.console.print(*objects, end=end)
        else:
            print(*objects, end=end)

    def stream_text(self, text: str) -> None:
        if not self.enabled or not text:
            return
        if self.console is not None:
            self.console.print(text, end="", markup=False, highlight=False)
        else:
            print(text, end="", flush=True)

    def stream_marker(self, *, marker_style: str) -> None:
        if not self.enabled:
            return
        if self.console is not None and Text is not None:
            renderable = Text("● ", style=marker_style)
            self.console.print(renderable, end="", highlight=False)
        else:
            print("● ", end="", flush=True)

    def divider(self) -> None:
        if not self.enabled:
            return
        if self.console is not None and Rule is not None:
            self.console.print(Rule(style="dim"))
        else:
            print("-" * 72)

    def header(self, session_id: str, model: str | None) -> None:
        if not self.enabled:
            return
        title = f"BigCode session {session_id}"
        subtitle = f"model: {model or '(未配置)'}"
        if self.console is not None and Panel is not None:
            self.console.print(Panel(subtitle, title=title, border_style="cyan"))
        else:
            print(title)
            print(subtitle)

    def warning(self, message: str) -> None:
        if self.console is not None:
            self.print(f"[yellow]{message}[/yellow]")
        else:
            self.print(f"Warning: {message}")

    def error(self, message: str) -> None:
        if self.console is not None:
            self.print(f"[red]{message}[/red]")
        else:
            self.print(f"Error: {message}")

    def tool_call(self, name: str, tool_id: str) -> None:
        if self.console is not None:
            self.print(f"\n[bold cyan]工具[/bold cyan] {name} [dim]{tool_id}[/dim]")
        else:
            self.print(f"\n[tool] {name} ({tool_id})")

    def status_table(self, rows: dict[str, Any]) -> None:
        for key, value in rows.items():
            self.print(f"{key}: {value}")

    def plan_approval(self, plan_file: str, plan: str) -> None:
        if not self.enabled:
            return
        if self.console is not None and Panel is not None and Markdown is not None and Rule is not None:
            self.console.print(Panel(str(plan_file), title="Plan Approval", border_style="cyan"))
            self.console.print(Markdown(plan))
            self.console.print(Rule("Approve plan", style="dim"))
            return
        self.print("\n--- Plan Approval Request ---")
        self.print(f"Plan file: {plan_file}")
        self.print(plan)
        self.print("--- End Plan ---")
