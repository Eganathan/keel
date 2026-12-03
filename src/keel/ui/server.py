"""The local web UI: a small HTTP server on this machine only, serving one page and a JSON API.

Standard library only, no framework. Who may talk to it: only a browser that was given the session token (the
URL `keel ui` opens), which then holds it in an HTTP-only, same-site cookie; API calls must also carry a custom
header (a cross-site page cannot add one) and a local `Host` name (which stops DNS rebinding). It binds to
127.0.0.1. Everything it does goes through the same `Toolbox`, importers and checks as the command line and the
MCP server, as client `ui`, so the same rules, masking and audit apply.
"""

from __future__ import annotations

import hmac
import json
import re
import secrets
import shlex
import shutil
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from keel import __version__
from keel.agents import plan_agent_files, write_plans
from keel.discover import discover
from keel.doctor import diagnose
from keel.errors import ConflictError, KeelError, NotFoundError
from keel.importers import run_import
from keel.minimd import to_html
from keel.presets import install_tracker
from keel.projects import PROJECTS, project_dir
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

STATIC = Path(__file__).parent / "static"
HELP = Path(__file__).parent / "help"
MAX_BODY = 1_000_000
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}
AGENT_CHOICES = {"skill", "agents-md", "hooks", "all"}
_LOCK = threading.Lock()  # a workspace has one writer at a time


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class State:
    def __init__(self, folder: Path, create_in: Path, token: str) -> None:
        self.folder = folder  # the workspace folder (it may not exist yet)
        self.create_in = create_in
        self.token = token

    @property
    def exists(self) -> bool:
        return (self.folder / Workspace.CONFIG).is_file()

    def workspace(self) -> Workspace:
        if not self.exists:
            raise ApiError(409, "there is no workspace yet: run the setup first")
        return Workspace.open(self.folder)


def _status_of(error: Exception) -> int:
    cause: BaseException = error
    if isinstance(error, ToolError) and error.__cause__ is not None:
        cause = error.__cause__  # a ToolError wraps the error that explains the status
    if isinstance(cause, NotFoundError):
        return 404
    if isinstance(cause, ConflictError):
        return 409
    return 400


# -- API handlers: (state, query, body) -> JSON-able ---------------------------------------------------------


def api_state(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "version": __version__,
        "folder": str(state.create_in),
        "workspace": None,
        "collections": [],
    }
    if state.exists:
        ws = state.workspace()
        info["workspace"] = {
            "name": ws.config["name"],
            "root": str(ws.root),
            "project_dir": str(project_dir(ws)),
        }
        info["collections"] = Toolbox(ws, client="ui").call("get_context")["collections"]
    return info


def api_init(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    if state.exists:
        raise ApiError(409, "a workspace already exists here")
    name = str(body.get("name") or state.create_in.name).strip() or state.create_in.name
    workspace = Workspace.init(state.folder, name)
    if body.get("preset", True):
        install_tracker(workspace, definition_of_done=bool(body.get("dod")))
    return {"ok": True, "name": name}


def api_call(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    box = Toolbox(state.workspace(), client="ui")
    tool = str(body.get("tool", ""))
    if tool not in {t.name for t in box.tools()}:
        raise ApiError(400, f"{tool or 'that tool'} is not available")
    arguments = body.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise ApiError(400, "arguments must be an object")
    return {"result": box.call(tool, arguments)}


def _mcp_commands(root: Path) -> dict[str, str]:
    path = shlex.quote(str(root))
    runner = (
        "keel"
        if shutil.which("keel")
        else 'uvx --from "keelhq[mcp] @ git+https://github.com/Eganathan/keel.git" keel'
    )
    return {
        "claude": f"claude mcp add keel -- {runner} mcp --workspace {path}",
        "generic": f"{runner} mcp --workspace {path}",
    }


def api_status(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    if not state.exists:
        return {"workspace": False}
    ws = state.workspace()
    project = project_dir(ws)
    found = discover(ws)
    report = diagnose(ws.root)

    def done(what: str) -> bool:
        return not any(p.changed for p in plan_agent_files(project, what))

    try:
        agent = {"skill": done("skill"), "agents_md": done("agents-md"), "hooks": done("hooks")}
    except (
        ConflictError
    ):  # a settings file we cannot read: not done, and the wizard will say why on apply
        agent = {"skill": done("skill"), "agents_md": done("agents-md"), "hooks": False}
    return {
        "workspace": True,
        "project_dir": str(project),
        "projects": {"registered": sum(1 for c in found if c.registered), "found": len(found)},
        "agent": agent,
        "doctor": {"errors": report.errors, "warnings": report.warnings},
        "mcp": _mcp_commands(ws.root),
    }


def api_discover(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    return {"candidates": [c.to_document() for c in discover(state.workspace())]}


def api_discover_apply(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    ws = state.workspace()
    wanted = {str(p) for p in body.get("paths", [])}
    chosen = [
        c.to_item() for c in discover(ws) if c.path in wanted
    ]  # only folders discover itself found
    report = run_import(ws, PROJECTS, chosen, apply=True)
    return {
        "created": len(report.created),
        "unchanged": len(report.unchanged),
        "problems": report.problems,
    }


def _plans(state: State, what: str) -> tuple[Path, Any]:
    if what not in AGENT_CHOICES:
        raise ApiError(400, "what must be one of: " + ", ".join(sorted(AGENT_CHOICES)))
    project = project_dir(state.workspace())
    return project, plan_agent_files(project, what)


def api_agent_preview(state: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    project, plans = _plans(state, (query.get("what") or [""])[0])
    return {
        "files": [
            {
                "label": p.label,
                "path": p.path.relative_to(project).as_posix(),
                "changed": p.changed,
                "diff": p.diff(),
                "proposed": p.proposed,
            }
            for p in plans
        ]
    }


def api_agent_apply(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    project, plans = _plans(state, str(body.get("what", "")))
    return {"written": [p.relative_to(project).as_posix() for p in write_plans(plans)]}


def _help_names() -> list[str]:
    return sorted(p.stem for p in HELP.glob("*.md"))


def _help_title(text: str, fallback: str) -> str:
    match = re.search(r"^#\s+(.+)$", text, re.M)
    return match.group(1).strip() if match else fallback


def api_help_list(_s: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    order = ["getting-started", "concepts", "agents", "onboarding", "connectors", "safety"]
    names = sorted(_help_names(), key=lambda n: (order.index(n) if n in order else len(order), n))
    return {
        "pages": [
            {"name": n, "title": _help_title((HELP / f"{n}.md").read_text(encoding="utf-8"), n)}
            for n in names
        ]
    }


def api_help_page(name: str) -> dict[str, Any]:
    if name not in _help_names():
        raise ApiError(404, "no such help page")
    text = (HELP / f"{name}.md").read_text(encoding="utf-8")
    return {"name": name, "title": _help_title(text, name), "html": to_html(text)}


GET_ROUTES = {
    "/api/state": api_state,
    "/api/setup/status": api_status,
    "/api/setup/discover": api_discover,
    "/api/setup/agent": api_agent_preview,
    "/api/help": api_help_list,
}
POST_ROUTES = {
    "/api/call": api_call,
    "/api/setup/init": api_init,
    "/api/setup/discover": api_discover_apply,
    "/api/setup/agent": api_agent_apply,
}


class Handler(BaseHTTPRequestHandler):
    server_version = "keel"
    protocol_version = "HTTP/1.1"

    @property
    def state(self) -> State:
        return self.server.state  # type: ignore[attr-defined, no-any-return]

    def log_message(self, *_: object) -> None:  # quiet: the terminal belongs to the user
        pass

    # -- plumbing ---------------------------------------------------------------------------------------

    def _send(
        self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
        )
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _text(self, status: int, message: str) -> None:
        self._send(status, message.encode("utf-8"), "text/plain; charset=utf-8")

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]  # type: ignore[index]
        return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _cookie_ok(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "keel" and hmac.compare_digest(value, self.state.token):
                return True
        return False

    def _guard(self, api: bool) -> bool:
        """True when the request may proceed; otherwise the refusal has been sent."""
        if not self._host_ok():
            self._text(403, "unexpected host name")
            return False
        if not self._cookie_ok():
            self._text(401, "Open Keel with `keel ui`: this page needs its session link.")
            return False
        if api and self.headers.get("X-Keel") != "1":
            self._text(403, "missing header")
            return False
        return True

    # -- routes -----------------------------------------------------------------------------------------

    def do_GET(self) -> None:
        url = urlparse(self.path)
        token = (parse_qs(url.query).get("t") or [""])[0]
        if token:
            if not self._host_ok() or not hmac.compare_digest(token, self.state.token):
                self._text(401, "That link is not valid. Open Keel with `keel ui`.")
                return
            cookie = f"keel={self.state.token}; HttpOnly; SameSite=Strict; Path=/"
            self._send(302, b"", "text/plain", {"Location": url.path or "/", "Set-Cookie": cookie})
            return
        if url.path.startswith("/api/help/"):
            if self._guard(api=True):
                self._run(lambda: api_help_page(url.path.removeprefix("/api/help/")))
            return
        if url.path.startswith("/api/"):
            handler = GET_ROUTES.get(url.path)
            if not self._guard(api=True):
                return
            if handler is None:
                self._text(404, "not found")
                return
            self._run(lambda: handler(self.state, parse_qs(url.query), None))
            return
        if not self._guard(api=False):
            return
        name = (
            "index.html"
            if url.path in {"", "/"}
            else url.path.removeprefix("/static/")
            if url.path.startswith("/static/")
            else ""
        )
        target = STATIC / name
        if (
            not name
            or target.suffix not in CONTENT_TYPES
            or target.parent != STATIC
            or not target.is_file()
        ):
            self._text(404, "not found")
            return
        self._send(200, target.read_bytes(), CONTENT_TYPES[target.suffix])

    def do_POST(self) -> None:
        url = urlparse(self.path)
        if not self._guard(api=True):
            return
        handler = POST_ROUTES.get(url.path)
        if handler is None:
            self._text(404, "not found")
            return
        if "json" not in (self.headers.get("Content-Type") or ""):
            self.close_connection = True  # the body was not read
            self._text(415, "send JSON")
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._text(413, "too large")
            self.close_connection = True
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._text(400, "that is not valid JSON")
            return
        if not isinstance(body, dict):
            self._text(400, "the body must be a JSON object")
            return
        with _LOCK:
            self._run(lambda: handler(self.state, {}, body))

    def _run(self, action: Any) -> None:
        try:
            self._json(200, action())
        except ApiError as error:
            self._json(error.status, {"error": str(error)})
        except KeelError as error:
            self._json(_status_of(error), {"error": str(error)})
        except Exception as error:  # a bug: say so, without details
            self._json(500, {"error": f"unexpected error ({type(error).__name__})"})


def build_server(folder: Path, create_in: Path, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """A server bound to this machine only. Returns it and its session token."""
    token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.state = State(folder, create_in, token)  # type: ignore[attr-defined]
    return server, token


def serve(folder: Path, create_in: Path, *, port: int = 8765, open_browser: bool = True) -> None:
    """Run the UI until interrupted, opening the browser on the session link."""
    server: ThreadingHTTPServer | None = None
    token = ""
    for candidate in range(port, port + 20):
        try:
            server, token = build_server(folder, create_in, candidate)
            break
        except OSError:
            continue
    if server is None:
        raise KeelError(f"no free port from {port} to {port + 19}: use --port")
    url = f"http://127.0.0.1:{server.server_port}/?t={token}"
    print(f"Keel is running at {url}\nPress Ctrl-C to stop.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
