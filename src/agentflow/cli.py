"""agentflow: start the app and open it in the browser."""

from __future__ import annotations

import argparse
import asyncio
import sys
import webbrowser
from pathlib import Path

from . import __version__, backends
from .orchestrator import load_org
from .server import App

NAMES = {"api": "the Claude API", "claude-code": "Claude Code", "": "nothing yet"}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="agentflow", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--runs", type=Path, default=Path("agentflow-runs"),
                        help="folder that keeps every run (default: ./agentflow-runs)")
    parser.add_argument("--org", type=Path, help="JSON file with your own teams, model and limits")
    parser.add_argument("--backend", choices=["auto", "api", "claude-code"], default="auto",
                        help="how agents reach Claude (default: the API if there is a key, else Claude Code)")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port")
    parser.add_argument("--no-browser", action="store_true", help="print the address and do not open it")
    args = parser.parse_args(argv)
    try:
        org = load_org(args.org)
    except (OSError, ValueError, KeyError, TypeError) as err:
        sys.exit(f"Could not use {args.org}: {err}")

    async def serve():
        app = App(args.runs, org, args.backend, port=args.port)
        app.listen()
        print(f"agentflow: {app.url}\nAgents reach Claude through {NAMES[backends.pick(args.backend)]}. "
              "Press Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            webbrowser.open(app.url)
        try:
            await asyncio.Event().wait()
        finally:
            going = [r for r in app.runs.values() if r.active]
            for run in going:
                run.stop()
            await asyncio.gather(*(r.task for r in going), return_exceptions=True)

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
