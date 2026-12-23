"""The local web app: a small server that runs the organization and shows the canvas.

Built the way analysis-graph's own tab is: tornado on 127.0.0.1, one WebSocket, a token in the
address. A VS Code extension can start this same server and show it in a tab.
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

import tornado.web
import tornado.websocket

from . import backends, demo
from .orchestrator import GATES, Run
from .state import compare

STATIC = Path(__file__).parent / "static"


class App:
    def __init__(self, runs: Path, org: dict, backend: str = "auto", host: str = "127.0.0.1",
                 port: int = 0, token: str | None = None):
        self.root, self.org, self.backend_choice = Path(runs), org, backend
        self.host, self.port = host, port
        self.token = token or secrets.token_urlsafe(24)
        self.clients: set[Socket] = set()
        self.runs: dict[str, Run] = {}
        self.root.mkdir(parents=True, exist_ok=True)
        for folder in sorted(self.root.iterdir()):
            if (folder / "run.json").exists():
                try:
                    self.runs[folder.name] = Run.load(folder, self.changed)
                except Exception as err:  # one damaged run should not hide the others
                    print(f"Could not open {folder.name}: {err!r}", file=sys.stderr)

    # ---------------------------------------------------------------- what the page sees
    def summary(self) -> dict:
        backend = backends.pick(self.backend_choice)
        return {"type": "runs", "backend": backend, "model": self.org["model"], "gates": GATES,
                "teams": len(self.org["teams"]),
                "runs": [{"id": r.folder.name, "question": r.meta["question"], "scripted": r.meta["scripted"],
                          "status": r.state["status"], "waiting": bool(r.state["gate"])}
                         for r in reversed(self.runs.values())]}

    @staticmethod
    def full(run: Run) -> dict:
        return {"type": "state", "state": run.state, "compare": compare(run.state)}

    def changed(self, run: Run) -> None:
        now = (run.state["status"], bool(run.state["gate"]))
        news = now != getattr(run, "_shown", None)
        run._shown = now
        for client in list(self.clients):
            if client.watching == run.folder.name:
                client.say(self.full(run))
            if news:
                client.say(self.summary())

    # ---------------------------------------------------------------- what the page asks for
    def _backend(self, run_meta: dict):
        if run_meta["scripted"]:
            return demo.ScriptedBackend(), demo.fetch
        choice = backends.pick(self.backend_choice)
        if not choice:
            raise ValueError("Connect Claude first: set ANTHROPIC_API_KEY or sign in to Claude Code, "
                             "then start the app again")
        org = run_meta["org"]
        return (backends.make(choice, model=org["model"], effort=org.get("effort", "medium"),
                              searches=org.get("searches_per_agent", 12)),)

    def handle(self, client: "Socket", message: dict) -> None:
        kind = message.get("type")
        if kind == "start":
            scripted = bool(message.get("example"))
            meta = {"scripted": scripted, "org": self.org}
            parts = self._backend(meta)
            run = Run.create(self.root, demo.QUESTION if scripted else str(message.get("question") or ""),
                             self.org, parts[0].name, message.get("gates") or [], scripted, self.changed)
            self.runs[run.folder.name] = run
            client.watching = run.folder.name
            run.start(*parts)
            self.changed(run)
            return
        run = self.runs.get(message.get("run"))
        if run is None:
            raise ValueError("That run is no longer here")
        if kind == "open":
            client.watching = run.folder.name
            client.say(self.full(run))
        elif kind == "decide":
            run.decide(message.get("gate"), message.get("decision") or {})
        elif kind == "stop":
            run.stop()
        elif kind == "resume":
            run.resume(*self._backend(run.meta))

    # ---------------------------------------------------------------- serving
    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/?token={self.token}"

    def make_app(self) -> tornado.web.Application:
        return tornado.web.Application([
            (r"/", Page, {"app": self}),
            (r"/ws", Socket, {"app": self}),
            (r"/static/(.*)", Static, {"path": str(STATIC)}),
        ])

    def listen(self) -> None:
        server = self.make_app().listen(self.port, address=self.host)
        self.port = next(iter(server._sockets.values())).getsockname()[1]


class Guarded(tornado.web.RequestHandler):
    def initialize(self, app: App):
        self.app = app

    def prepare(self):
        if not secrets.compare_digest(self.get_argument("token", "").encode(), self.app.token.encode()):
            raise tornado.web.HTTPError(403)


class Page(Guarded):
    def get(self):
        self.set_header("Cache-Control", "no-store")
        self.set_header("Referrer-Policy", "no-referrer")  # source links must not carry the token
        self.write((STATIC / "index.html").read_text(encoding="utf-8"))


class Static(tornado.web.StaticFileHandler):
    def set_extra_headers(self, path):
        self.set_header("Cache-Control", "no-store")


class Socket(Guarded, tornado.websocket.WebSocketHandler):
    watching = ""

    def check_origin(self, origin: str) -> bool:
        return urlsplit(origin).netloc == self.request.host

    def open(self):
        self.app.clients.add(self)
        self.say(self.app.summary())

    def on_close(self):
        self.app.clients.discard(self)

    def say(self, message: dict) -> None:
        try:
            self.write_message(json.dumps(message, ensure_ascii=False))
        except tornado.websocket.WebSocketClosedError:
            self.app.clients.discard(self)

    def on_message(self, raw):
        try:
            self.app.handle(self, json.loads(raw))
        except ValueError as err:
            self.say({"type": "problem", "text": str(err)})
