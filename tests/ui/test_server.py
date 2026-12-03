"""The local UI server: who may talk to it, what the API does, and that setup writes what it previews."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from keel.presets import install_tracker
from keel.store import Workspace
from keel.ui.server import build_server


@dataclass
class Client:
    port: int
    token: str
    cookie: str = ""

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        headers: dict[str, str] | None = None,
        authed: bool = True,
        api_header: bool = True,
        raw: bytes | None = None,
    ) -> tuple[int, Any, http.client.HTTPMessage]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        sent = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        if authed and self.cookie:
            sent["Cookie"] = self.cookie
        if api_header and path.startswith("/api/"):
            sent["X-Keel"] = "1"
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            sent["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=sent)
        response = conn.getresponse()
        payload = response.read()
        kind = response.getheader("Content-Type") or ""
        parsed: Any = json.loads(payload) if "json" in kind and payload else payload
        conn.close()
        return response.status, parsed, response.msg

    def login(self) -> None:
        status, _, headers = self.request("GET", f"/?t={self.token}", authed=False)
        assert status == 302
        self.cookie = (headers["Set-Cookie"] or "").split(";")[0]

    def get(self, path: str, **kw: Any) -> tuple[int, Any]:
        status, body, _ = self.request("GET", path, **kw)
        return status, body

    def post(self, path: str, body: Any = None, **kw: Any) -> tuple[int, Any]:
        status, parsed, _ = self.request("POST", path, {} if body is None else body, **kw)
        return status, parsed


def serve(folder: Path, create_in: Path) -> Iterator[Client]:
    server, token = build_server(folder, create_in, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = Client(server.server_address[1], token)
    client.login()
    yield client
    server.shutdown()
    server.server_close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "proj").mkdir()
    return tmp_path / "proj"


@pytest.fixture
def empty(project: Path) -> Iterator[Client]:
    yield from serve(project / ".keel", project)  # a workspace folder that does not exist yet


@pytest.fixture
def live(project: Path) -> Iterator[Client]:
    ws = Workspace.init(project / ".keel", "Live")
    install_tracker(ws)
    yield from serve(project / ".keel", project)


# -- who may talk to it ------------------------------------------------------------------------------------


def test_nothing_is_served_without_the_session_token(empty: Client) -> None:
    for path in ("/", "/static/app.js", "/api/state"):
        status, _ = empty.get(path, authed=False)
        assert status == 401, path
    status, _, _ = empty.request("GET", "/?t=wrong", authed=False)
    assert status == 401


def test_the_cookie_is_http_only_and_same_site(empty: Client) -> None:
    status, _, headers = empty.request("GET", f"/?t={empty.token}", authed=False)
    cookie = headers["Set-Cookie"]
    assert status == 302 and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert headers["Location"] == "/"
    status, page = empty.get("/")
    assert status == 200 and b"Keel" in page


def test_api_calls_need_the_custom_header_and_a_local_host_name(empty: Client) -> None:
    assert (
        empty.get("/api/state", api_header=False)[0] == 403
    )  # a plain cross-site request cannot add it
    assert empty.get("/api/state", headers={"Host": "evil.example"})[0] == 403  # DNS rebinding
    assert empty.get("/api/state")[0] == 200


def test_post_bodies_are_checked(empty: Client) -> None:
    status, _, _ = empty.request(
        "POST", "/api/call", raw=b"{ nope", headers={"Content-Type": "application/json"}
    )
    assert status == 400
    try:  # the server refuses without reading the body, so the sender may see the connection close
        status, _, _ = empty.request(
            "POST", "/api/call", raw=b"x" * 2_000_000, headers={"Content-Type": "application/json"}
        )
        assert status == 413
    except (ConnectionResetError, BrokenPipeError):
        pass
    status, _, _ = empty.request(
        "POST", "/api/call", raw=b"{}", headers={"Content-Type": "text/plain"}
    )
    assert status == 415


def test_static_files_are_an_allowlist(empty: Client) -> None:
    status, body, headers = empty.request("GET", "/static/app.js")
    assert status == 200 and "javascript" in headers["Content-Type"] and b"function" in body
    for path in ("/static/../server.py", "/static/nope.js", "/static/%2e%2e/server.py"):
        assert empty.get(path)[0] == 404, path


# -- state and first-run setup -----------------------------------------------------------------------------


def test_state_without_a_workspace(empty: Client, project: Path) -> None:
    status, state = empty.get("/api/state")
    assert status == 200 and state["workspace"] is None and state["folder"] == str(project)


def test_init_creates_the_workspace_once(empty: Client, project: Path) -> None:
    status, result = empty.post("/api/setup/init", {"name": "My command center", "preset": True})
    assert status == 200 and (project / ".keel" / "keel.config.json").is_file()
    state = empty.get("/api/state")[1]
    assert state["workspace"]["name"] == "My command center"
    assert {c["id"] for c in state["collections"]} >= {"todos", "docs", "projects"}
    assert empty.post("/api/setup/init", {"name": "Again"})[0] == 409
    assert result["ok"] is True


def test_state_lists_the_collections(live: Client) -> None:
    state = live.get("/api/state")[1]
    assert state["workspace"]["name"] == "Live" and state["version"]
    assert "todos" in {c["id"] for c in state["collections"]}


# -- the tools through the API -----------------------------------------------------------------------------


def test_call_runs_a_tool_and_writes_are_audited_as_the_ui(live: Client, project: Path) -> None:
    item = {"collection": "todos", "id": "first", "title": "First", "description": "A todo."}
    status, result = live.post("/api/call", {"tool": "add_item", "arguments": item})
    assert status == 200 and result["result"]["state"] == "open"
    status, result = live.post(
        "/api/call", {"tool": "list_items", "arguments": {"collection": "todos"}}
    )
    assert [i["id"] for i in result["result"]["items"]] == ["first"]
    audit = (project / ".keel" / "local" / "audit.jsonl").read_text()
    assert '"client": "ui"' in audit and '"tool": "add_item"' in audit


def test_call_refuses_unknown_and_unavailable_tools(live: Client) -> None:
    assert live.post("/api/call", {"tool": "nope", "arguments": {}})[0] == 400
    status, result = live.post(
        "/api/call", {"tool": "send_message", "arguments": {"connector": "x", "text": "y"}}
    )
    assert status == 400 and "error" in result  # sending is not set up


def test_errors_carry_a_message_and_a_fitting_status(live: Client) -> None:
    status, result = live.post(
        "/api/call", {"tool": "get_item", "arguments": {"collection": "todos", "id": "ghost"}}
    )
    assert status == 404 and "ghost" in result["error"]
    live.post(
        "/api/call",
        {
            "tool": "add_item",
            "arguments": {"collection": "todos", "id": "a", "title": "A", "description": "d"},
        },
    )
    status, _ = live.post(
        "/api/call",
        {
            "tool": "add_item",
            "arguments": {"collection": "todos", "id": "a", "title": "A", "description": "d"},
        },
    )
    assert status == 409


# -- the setup wizard --------------------------------------------------------------------------------------


def test_setup_status_reflects_what_is_done(live: Client, project: Path) -> None:
    (project / "app").mkdir()
    (project / "app" / "package.json").write_text("{}", encoding="utf-8")
    status = live.get("/api/setup/status")[1]
    assert status["workspace"] is True
    assert status["projects"] == {"registered": 0, "found": 1}
    assert status["agent"] == {"skill": False, "agents_md": False, "hooks": False}
    assert status["doctor"]["errors"] == 0
    assert (
        "claude mcp add keel" in status["mcp"]["claude"]
        and str(project / ".keel") in status["mcp"]["claude"]
    )


def test_discover_then_register_the_chosen_projects(live: Client, project: Path) -> None:
    for name in ("app", "site"):
        (project / name).mkdir()
        (project / name / "package.json").write_text("{}", encoding="utf-8")
    found = live.get("/api/setup/discover")[1]["candidates"]
    assert {c["path"] for c in found} == {"app", "site"} and not any(c["registered"] for c in found)
    status, result = live.post("/api/setup/discover", {"paths": ["app"]})
    assert status == 200 and result["created"] == 1
    assert live.get("/api/setup/status")[1]["projects"] == {"registered": 1, "found": 2}
    assert (
        live.post("/api/setup/discover", {"paths": ["../etc"]})[1]["created"] == 0
    )  # only discovered paths


def test_agent_files_are_previewed_then_written(live: Client, project: Path) -> None:
    status, preview = live.get("/api/setup/agent?what=hooks")
    assert status == 200 and preview["files"][0]["changed"] is True
    assert "SessionStart" in preview["files"][0]["diff"]
    assert not (project / ".claude" / "settings.json").exists()
    status, result = live.post("/api/setup/agent", {"what": "hooks"})
    assert status == 200 and result["written"] == [".claude/settings.json"]
    assert live.get("/api/setup/status")[1]["agent"]["hooks"] is True
    assert (
        live.post("/api/setup/agent", {"what": "hooks"})[1]["written"] == []
    )  # nothing left to do


def test_agent_setup_refuses_a_broken_settings_file_and_unknown_choices(
    live: Client, project: Path
) -> None:
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text("{ nope", encoding="utf-8")
    assert live.post("/api/setup/agent", {"what": "hooks"})[0] == 409
    assert (project / ".claude" / "settings.json").read_text() == "{ nope"
    assert live.post("/api/setup/agent", {"what": "everything"})[0] == 400
    assert live.get("/api/setup/agent?what=bad")[0] == 400


# -- help --------------------------------------------------------------------------------------------------


def test_help_pages_are_listed_and_rendered(live: Client) -> None:
    pages = live.get("/api/help")[1]["pages"]
    names = {p["name"] for p in pages}
    assert {"getting-started", "agents", "safety"} <= names
    status, page = live.get("/api/help/getting-started")
    assert status == 200 and "<h1>" in page["html"] and page["title"]
    assert live.get("/api/help/ghost")[0] == 404
    assert live.get("/api/help/..%2fserver")[0] == 404
