from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path


def _use_checkout_as_package() -> None:
    """Let ``python cli.py`` run straight from a checkout, whatever the folder is called.

    The repository root is the ``bigcode`` package, which Python cannot import by name from
    inside itself, and a folder with any other name is never found by ``import bigcode``.
    """
    import importlib.util

    root = Path(__file__).resolve().parent
    if "bigcode" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "bigcode", root / "__init__.py", submodule_search_locations=[str(root)]
        )
        package = importlib.util.module_from_spec(spec)
        sys.modules["bigcode"] = package
        spec.loader.exec_module(package)


if __package__ in (None, ""):
    _use_checkout_as_package()

from bigcode.bootstrap import AgentSession, list_sessions, open_mcp
from bigcode.coding.snapshot import SessionListItem
from bigcode.connections.config import load_runtime_config
from bigcode.connections.fs import LocalFileReader
from bigcode.connections.tls import configure_system_ca_bundle
from bigcode.connections.diagnostics import probe_provider
from bigcode.connections.process.sandbox import HostSandbox
from bigcode.modes.doctor import build_doctor_report, render_doctor_report
from bigcode.modes.repl import run_repl
from bigcode.modes.run import run_once
from bigcode.modes.teammate import load_teammate_prompt


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bigcode", description="Interactive BigCode coding agent")
    parser.add_argument("command", nargs="?", default="repl", choices=["repl", "resume", "run", "doctor"], help="Command to run")
    parser.add_argument("arg", nargs="?", help="Prompt for run, or session id for resume")
    parser.add_argument("--cwd", default=".", help="Workspace cwd")
    parser.add_argument("--model", dest="model_ref", help="Model reference provider:model")
    parser.add_argument("--non-interactive", action="store_true", help="Disable prompts and convert permission asks to denial")
    parser.add_argument("--event-stream", choices=["off", "jsonl"], default="off", help="Emit machine-readable run events instead of plain text output")
    parser.add_argument("--no-probe", action="store_true", help="Do not make provider or MCP probe requests in doctor")
    parser.add_argument("--timeout", type=float, default=10.0, help="Provider probe timeout in seconds for doctor")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    config = load_runtime_config(Path(args.cwd))
    home = getattr(config, "bigcode_home", None)
    if home is not None:
        try:
            # Antivirus and corporate roots live in the OS store, not in certifi.
            configure_system_ca_bundle(home)
        except OSError:
            pass
    if args.command == "doctor":
        mcp = open_mcp(config)
        try:
            report = asyncio.run(
                build_doctor_report(
                    config,
                    model_ref=args.model_ref,
                    probe=not args.no_probe,
                    timeout=args.timeout,
                    mcp_manager=mcp,
                    reader=LocalFileReader(),
                    sandbox=HostSandbox(),
                    probe_provider=probe_provider,
                )
            )
        finally:
            # The command owns this manager, unlike a session's, so it closes what it opened.
            asyncio.run(mcp.close_all())
        print(render_doctor_report(report), end="")
        if report.has_errors:
            raise SystemExit(1)
        return

    if args.command == "resume" and not args.arg:
        print(_render_resume_list(list_sessions(config)), end="")
        return

    if args.event_stream != "off" and args.command != "run":
        raise SystemExit("--event-stream is currently supported only with `bigcode run`.")

    teammate_session_id = os.environ.get("BIGCODE_TEAM_AGENT_ID", "").strip() or None
    teammate_transcript_path = os.environ.get("BIGCODE_TEAM_TRANSCRIPT_PATH", "").strip() or None
    teammate_prompt = load_teammate_prompt()
    session_id = args.arg if args.command == "resume" else teammate_session_id
    session = AgentSession(
        config,
        session_id=session_id,
        model_ref=args.model_ref,
        non_interactive=args.non_interactive,
        transcript_path=Path(teammate_transcript_path) if teammate_transcript_path else None,
        load_transcript=bool(teammate_transcript_path) or args.command == "resume",
    )
    if args.command == "run":
        prompt = args.arg or teammate_prompt
        if not prompt and session.team_role != "teammate":
            raise SystemExit("bigcode run requires a prompt argument")
        asyncio.run(run_once(session, prompt, event_stream=args.event_stream))
        return
    try:
        asyncio.run(run_repl(session))
    except KeyboardInterrupt:
        pass


def _render_resume_list(items: list[SessionListItem]) -> str:
    if not items:
        return "No resumable sessions.\n"
    lines = ["id\tupdated_at\tmodel\tmessages\tcwd"]
    for item in items:
        lines.append(
            "\t".join(
                [
                    item.session_id,
                    _format_time(item.updated_at),
                    item.model or "",
                    str(item.message_count),
                    item.cwd,
                ]
            )
        )
    return "\n".join(lines) + "\n"


def _format_time(timestamp: float) -> str:
    if not timestamp:
        return ""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(timestamp))


if __name__ == "__main__":
    main()
