"""The local UI server: who may talk to it, what the API does, and that setup writes what it previews."""

from __future__ import annotations

import http.client
import json
import re
import socket
import struct
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo
from tests.helpers import FakeOS

from keel import secrets
from keel.presets import install_tracker
from keel.store import Workspace
from keel.ui import server as ui_server
from keel.ui.server import build_server

__all__ = ["git_identity"]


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
    status, body, headers = empty.request("GET", "/static/components.js")
    assert status == 200 and b"const UI" in body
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
    assert status["agent"] == {"skill": False, "agents_md": False, "hooks": False, "mcp": False}
    assert live.post("/api/setup/agent", {"what": "mcp"})[1]["written"] == [".mcp.json"]
    assert live.get("/api/setup/status")[1]["agent"]["mcp"] is True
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


# -- editing: delete and docs ------------------------------------------------------------------------------


def _add(live: Client, item_id: str, **extra: Any) -> None:
    arguments = {
        "collection": "todos",
        "id": item_id,
        "title": item_id,
        "description": "d",
        **extra,
    }
    status, body = live.post("/api/call", {"tool": "add_item", "arguments": arguments})
    assert status == 200, body


def test_the_state_carries_the_workflows_the_page_needs_for_moves(live: Client) -> None:
    info = live.get("/api/state")[1]
    assert info["workflows"] and {"id", "states", "moves"} <= set(info["workflows"][0])


def test_delete_needs_cascade_for_sub_items_and_is_audited(live: Client, project: Path) -> None:
    _add(live, "parent-todo")
    _add(live, "child-todo", parent="parent-todo")
    status, body = live.post("/api/item/delete", {"collection": "todos", "id": "parent-todo"})
    assert status == 409 and "sub-item" in body["error"]
    status, body = live.post(
        "/api/item/delete", {"collection": "todos", "id": "parent-todo", "cascade": True}
    )
    assert status == 200 and body["deleted"] == ["child-todo", "parent-todo"]
    assert live.post("/api/item/delete", {"collection": "todos", "id": "ghost"})[0] == 404
    log = (project / ".keel" / "local" / "audit.jsonl").read_text(encoding="utf-8")
    assert '"tool": "delete_item"' in log and '"client": "ui"' in log


def test_an_agent_toolbox_still_has_no_delete(live: Client) -> None:
    assert live.post("/api/call", {"tool": "delete_item", "arguments": {}})[0] == 400


def _doc(live: Client, project: Path, relative: str, text: str = "# Hello\n") -> None:
    target = project / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    arguments = {
        "collection": "docs",
        "id": "my-doc",
        "title": "My doc",
        "description": "d",
        "path": relative,
    }
    assert live.post("/api/call", {"tool": "add_item", "arguments": arguments})[0] == 200


def test_a_doc_in_the_keel_folder_can_be_read_and_saved(live: Client, project: Path) -> None:
    _doc(live, project, ".keel/docs/app/structure.md")
    status, doc = live.get("/api/doc?collection=docs&id=my-doc")
    assert status == 200 and "<h1>Hello</h1>" in doc["html"]
    status, saved = live.post(
        "/api/doc/save",
        {"collection": "docs", "id": "my-doc", "markdown": "# Changed <script>x</script>\n"},
    )
    assert status == 200 and "<script>" not in saved["html"]
    assert (project / ".keel/docs/app/structure.md").read_text().startswith("# Changed")
    assert not list((project / ".keel/docs/app").glob(".tmp-*"))


def test_only_docs_inside_the_keel_docs_folder_can_be_touched(live: Client, project: Path) -> None:
    _doc(live, project, "README.md", "# mine\n")  # a project file, not a Keel doc
    assert live.get("/api/doc?collection=docs&id=my-doc")[0] == 404
    body = {"collection": "docs", "id": "my-doc", "markdown": "overwritten"}
    assert live.post("/api/doc/save", body)[0] == 404
    assert (project / "README.md").read_text() == "# mine\n"
    escape = "../README.md"  # a path that climbs out of the docs folder
    (project / ".keel" / "docs").mkdir(exist_ok=True)
    assert (
        live.post(
            "/api/call",
            {
                "tool": "update_item",
                "arguments": {"collection": "docs", "id": "my-doc", "path": ".keel/docs/" + escape},
            },
        )[0]
        == 200
    )
    assert live.post("/api/doc/save", body)[0] == 404
    assert (project / "README.md").read_text() == "# mine\n"


def test_a_doc_is_refused_when_it_is_too_large(live: Client, project: Path) -> None:
    _doc(live, project, ".keel/docs/app/big.md")
    body = {"collection": "docs", "id": "my-doc", "markdown": "x" * 600_000}
    assert live.post("/api/doc/save", body)[0] in {400, 413}


# -- import ------------------------------------------------------------------------------------------------


def test_a_checklist_is_previewed_then_imported_and_audited(live: Client, project: Path) -> None:
    (project / "backlog.md").write_text("- [ ] first thing\n- [x] second thing\n", encoding="utf-8")
    body = {"kind": "checklist", "path": "backlog.md", "collection": "todos"}
    status, preview = live.post("/api/import", body)
    assert status == 200 and not preview["applied"] and len(preview["created"]) == 2
    assert (
        live.post("/api/call", {"tool": "list_items", "arguments": {"collection": "todos"}})[1][
            "result"
        ]["items"]
        == []
    )
    status, done = live.post("/api/import", {**body, "apply": True})
    assert status == 200 and done["applied"] and len(done["created"]) == 2
    items = live.post("/api/call", {"tool": "list_items", "arguments": {"collection": "todos"}})
    assert len(items[1]["result"]["items"]) == 2
    assert '"tool": "import"' in (project / ".keel/local/audit.jsonl").read_text(encoding="utf-8")


def test_a_docs_folder_can_be_imported(live: Client, project: Path) -> None:
    (project / "notes").mkdir()
    (project / "notes" / "design.md").write_text("# Design\n\nHow it works.\n", encoding="utf-8")
    status, done = live.post(
        "/api/import", {"kind": "docs", "path": "notes", "collection": "docs", "apply": True}
    )
    assert status == 200 and len(done["created"]) == 1


def test_import_refuses_paths_outside_the_project_and_bad_input(
    live: Client, project: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "secret.md"
    outside.write_text("- [ ] stolen\n", encoding="utf-8")
    base = {"kind": "checklist", "collection": "todos"}
    for path in ("../secret.md", str(outside), "", "nothing.md"):
        status, _ = live.post("/api/import", {**base, "path": path})
        assert status in {400, 404}, path
    (project / "link.md").symlink_to(outside)
    assert live.post("/api/import", {**base, "path": "link.md"})[0] == 400  # a link out is refused
    (project / "dir").mkdir()
    assert live.post("/api/import", {**base, "path": "dir"})[0] == 400
    assert live.post("/api/import", {**base, "path": "dir", "kind": "other"})[0] == 400
    assert live.post("/api/import", {**base, "collection": "ghost", "path": "dir"})[0] == 404


# -- connectors and reports -------------------------------------------------------------------------------


def telegram(name: str = "ops") -> dict[str, Any]:
    return {
        "name": name,
        "kind": "telegram",
        "secret_env": "KEEL_TEST_TOKEN",  # secret-scan: allow
        "targets": {"me": "123456"},
    }


def test_there_are_no_connectors_and_sending_is_off_at_first(live: Client) -> None:
    status, body = live.get("/api/connectors")
    assert status == 200 and body["outbound"] == "off" and body["connectors"] == []
    assert {"platform", "keychain"} <= set(
        body
    )  # what the page needs to show how to save a secret here


def test_a_connector_is_saved_with_a_variable_name_never_a_value(
    live: Client, project: Path
) -> None:
    status, _ = live.post("/api/connectors/save", telegram())
    assert status == 200
    _, body = live.get("/api/connectors")
    [one] = body["connectors"]
    assert one["name"] == "ops" and one["kind"] == "telegram" and one["targets"] == ["me"]
    assert one["secret_env"] == "KEEL_TEST_TOKEN" and one["ready"] is False
    assert "123456" not in json.dumps(body)  # a chat id is not shown, only its name
    saved = (project / ".keel/local/connectors.json").read_text(encoding="utf-8")
    assert '"secret_ref": "env:KEEL_TEST_TOKEN"' in saved
    assert "connector_save" in (project / ".keel/local/audit.jsonl").read_text(encoding="utf-8")


def test_each_kind_of_connector_can_be_saved(live: Client) -> None:
    kinds = [
        telegram("a"),
        {"name": "b", "kind": "cliq", "secret_env": "KEEL_TEST_HOOK"},  # secret-scan: allow
        {
            "name": "c",
            "kind": "email",
            "host": "smtp.example.com",
            "sender": "me@example.com",
            "security": "starttls",
            "targets": {"me": "me@example.com"},
        },
    ]
    for kind in kinds:
        assert live.post("/api/connectors/save", kind)[0] == 200, kind
    _, body = live.get("/api/connectors")
    assert [c["name"] for c in body["connectors"]] == ["a", "b", "c"]


def test_a_bad_connector_is_refused_and_nothing_is_saved(live: Client, project: Path) -> None:
    bad = [
        {**telegram(), "name": "Bad Name"},
        {**telegram(), "secret_env": "not a name"},  # secret-scan: allow
        {**telegram(), "targets": {}},
        {**telegram(), "kind": "pigeon"},
        {"name": "x", "kind": "email", "host": "h", "sender": "nope", "targets": {"a": "b@c.d"}},
    ]
    for body in bad:
        assert live.post("/api/connectors/save", body)[0] == 400, body
    assert not (project / ".keel/local/connectors.json").exists()


def test_the_master_switch_takes_three_values(live: Client) -> None:
    live.post("/api/connectors/save", telegram())
    assert live.post("/api/connectors/outbound", {"mode": "confirm"})[0] == 200
    assert live.get("/api/connectors")[1]["outbound"] == "confirm"
    assert live.post("/api/connectors/outbound", {"mode": "always"})[0] == 400
    assert live.post("/api/connectors/outbound", {"mode": "off"})[0] == 200


def test_a_connector_can_be_removed(live: Client) -> None:
    live.post("/api/connectors/save", telegram())
    assert live.post("/api/connectors/remove", {"name": "ops"})[0] == 200
    assert live.get("/api/connectors")[1]["connectors"] == []
    assert live.post("/api/connectors/remove", {"name": "ops"})[0] == 404


def test_reports_are_listed_and_served_as_pdf_only_from_the_reports_folder(
    live: Client, project: Path
) -> None:
    assert live.get("/api/reports") == (200, {"reports": []})
    folder = project / ".keel/local/reports"
    folder.mkdir(parents=True)
    (folder / "weekly-2026-12-03.pdf").write_bytes(b"%PDF-1.4 fake")
    (folder / "notes.txt").write_text("not a report", encoding="utf-8")
    (folder / ".tmp-half.pdf").write_bytes(b"%PDF-")
    _, listing = live.get("/api/reports")
    assert [r["name"] for r in listing["reports"]] == ["weekly-2026-12-03.pdf"]
    status, body, headers = live.request("GET", "/report/weekly-2026-12-03.pdf")
    assert status == 200 and body == b"%PDF-1.4 fake"
    assert headers["Content-Type"] == "application/pdf"
    assert headers["X-Content-Type-Options"] == "nosniff"
    for name in (
        "notes.txt",
        "../keel.config.json",
        "..%2Fkeel.config.json",
        ".tmp-half.pdf",
        "x.pdf",
    ):
        assert live.get(f"/report/{name}")[0] == 404, name


def test_a_report_needs_the_session_like_everything_else(live: Client, project: Path) -> None:
    folder = project / ".keel/local/reports"
    folder.mkdir(parents=True)
    (folder / "a.pdf").write_bytes(b"%PDF-1.4")
    assert live.get("/report/a.pdf", authed=False)[0] == 401
    assert live.get("/api/reports", authed=False)[0] == 401


def test_a_connector_can_point_at_a_keychain_entry(
    live: Client, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeOS({"bot": "fake-" + "keychain-value"})
    monkeypatch.setattr(secrets, "_run", fake)
    monkeypatch.setattr(sys, "platform", "darwin")
    body = {"name": "tg", "kind": "telegram", "secret_keychain": "bot", "targets": {"me": "1"}}
    assert live.post("/api/connectors/save", body)[0] == 200
    saved = (project / ".keel/local/connectors.json").read_text(encoding="utf-8")
    assert '"secret_ref": "keychain:bot"' in saved
    [one] = live.get("/api/connectors")[1]["connectors"]
    assert one["secret"] == "keychain:bot" and one["secret_env"] is None and one["ready"] is True
    assert "fake-keychain-value" not in json.dumps(live.get("/api/connectors")[1])


def test_one_place_for_the_secret_and_a_valid_entry_name(live: Client) -> None:
    both = {**telegram(), "secret_keychain": "bot"}
    assert live.post("/api/connectors/save", both)[0] == 400
    bad = {"name": "x", "kind": "cliq", "secret_keychain": "not a name"}  # secret-scan: allow
    assert live.post("/api/connectors/save", bad)[0] == 400


def test_import_preview_carries_warnings(live: Client, project: Path) -> None:
    (project / "app").mkdir()
    (project / "app" / "package.json").write_text("{}", encoding="utf-8")
    live.post("/api/setup/discover", {"paths": ["app"]})
    (project / "b.md").write_text("- [ ] One\n", encoding="utf-8")
    body = {"kind": "checklist", "path": "b.md", "collection": "todos"}
    status, result = live.post("/api/import", body)
    assert status == 200 and not result["problems"]
    assert result["warnings"] and "--project" in result["warnings"][0]
    assert live.post("/api/import", {**body, "project": "app"})[1]["warnings"] == []


def test_a_page_without_the_session_link_explains_what_to_do(empty: Client) -> None:
    for target in ("/", "/?t=wrong"):
        status, body, headers = empty.request("GET", target, authed=False)
        text = body.decode()
        assert status == 401 and headers["Content-Type"].startswith("text/html")
        assert "session link" in text and "keel ui" in text and "uv tool install" in text
        assert empty.token not in text  # the explanation never carries the token
    status, body, headers = empty.request("GET", "/api/state", authed=False)
    assert status == 401 and headers["Content-Type"].startswith("text/plain")  # the API stays plain


# -- projects: the sidebar, the folder picker and tracking --------------------------------------------------


def test_the_folder_picker_lists_only_visible_folders_inside_the_project(
    live: Client, project: Path, tmp_path: Path
) -> None:
    for name in ("android", "ios", ".hidden", "node_modules"):
        (project / "projects" / name).mkdir(parents=True)
    (project / "projects" / "file.txt").write_text("not a folder")
    (tmp_path / "outside").mkdir()
    (project / "projects" / "escape").symlink_to(tmp_path / "outside")

    status, root = live.get("/api/fs")
    assert status == 200 and [f["name"] for f in root["folders"]] == ["projects"]
    status, inside = live.get("/api/fs?path=projects")
    assert [f["name"] for f in inside["folders"]] == [
        "android",
        "ios",
    ]  # no hidden, no dependency, no escape
    assert inside["parent"] == "" and inside["path"] == "projects"
    assert live.get("/api/fs?path=..")[0] == 400
    assert live.get("/api/fs?path=nope")[0] == 404
    assert live.get("/api/fs?path=projects/android")[1]["parent"] == "projects"


def test_folders_are_tracked_from_the_picker_and_listed_with_counts(
    live: Client, project: Path
) -> None:
    for name in ("android", "ios"):
        (project / "projects" / name).mkdir(parents=True)
    status, result = live.post(
        "/api/projects/track", {"paths": ["projects/android", "projects/ios"]}
    )
    assert status == 200 and result["tracked"] == ["android", "ios"]
    assert (
        live.post("/api/projects/track", {"paths": ["projects/android"]})[1]["tracked"] == []
    )  # once
    live.post(
        "/api/call",
        {
            "tool": "add_item",
            "arguments": {
                "collection": "todos",
                "id": "a",
                "title": "A",
                "description": "d",
                "fields": {"project": "android"},
            },
        },
    )
    status, listing = live.get("/api/projects")
    rows = {r["id"]: r for r in listing["projects"]}
    assert status == 200 and rows["android"]["state"] == "tracked" and rows["android"]["open"] == 1
    assert rows["ios"]["open"] == 0
    _, picker = live.get("/api/fs?path=projects")
    assert {f["name"]: f["tracked"] for f in picker["folders"]} == {"android": True, "ios": True}
    assert live.get("/api/counts?project=android")[1]["counts"]["todos"] == 1
    assert live.get("/api/counts?project=ios")[1]["counts"]["todos"] == 0
    assert live.get("/api/counts")[1]["counts"]["todos"] == 1
    assert live.get("/api/counts?project=nope")[0] == 404


def test_tracking_refuses_folders_outside_the_project_and_hidden_ones(
    live: Client, project: Path
) -> None:
    (project / ".secret").mkdir()
    for bad in (["../elsewhere"], [".secret"], ["nope"], [], "projects", [3]):
        assert live.post("/api/projects/track", {"paths": bad})[0] == 400, bad


def test_untracking_removes_the_record_and_the_work_stays(live: Client, project: Path) -> None:
    (project / "projects" / "android").mkdir(parents=True)
    live.post("/api/projects/track", {"paths": ["projects/android"]})
    live.post(
        "/api/call",
        {
            "tool": "add_item",
            "arguments": {
                "collection": "todos",
                "id": "a",
                "title": "A",
                "description": "d",
                "fields": {"project": "android"},
            },
        },
    )
    assert live.post("/api/projects/untrack", {"id": "android"})[0] == 200
    assert live.post("/api/projects/untrack", {"id": "android"})[0] == 404
    assert "android" not in [r["id"] for r in live.get("/api/projects")[1]["projects"]]
    status, listing = live.post(
        "/api/call", {"tool": "list_items", "arguments": {"collection": "todos"}}
    )
    assert [i["id"] for i in listing["result"]["items"]] == ["a"]
    log = (project / ".keel" / "local" / "audit.jsonl").read_text()
    assert '"track_project"' in log and '"untrack_project"' in log


def test_the_checklist_and_the_setup_mode_are_served(live: Client, project: Path) -> None:
    status, checklist = live.get("/api/setup/checklist")
    assert status == 200 and checklist["mode"] == "ask"
    assert [s["id"] for s in checklist["steps"]][:2] == ["workspace", "projects"]
    assert live.post("/api/setup/mode", {"mode": "auto"})[1] == {"mode": "auto"}
    assert live.get("/api/setup/checklist")[1]["mode"] == "auto"
    assert live.post("/api/setup/mode", {"mode": "sure"})[0] == 400


# -- connectors: check, find chats, test message ------------------------------------------------------------

FAKE_TOKEN = ":".join(
    ["987654321", "C" * 30]
)  # a fake bot token, built in parts for the secret scan


@pytest.fixture
def telegram_connector(
    live: Client, project: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Any, Client, Path]]:
    from tests.helpers import start_fake_telegram

    state, base, stop = start_fake_telegram()
    monkeypatch.setenv("KEEL_UI_TEST_TOKEN", FAKE_TOKEN)
    document = {
        "schema_version": 0,
        "outbound": "off",
        "connectors": {
            "me": {
                "kind": "telegram",
                "secret_ref": "env:KEEL_UI_TEST_TOKEN",
                "chats": {"me": "42"},
                "api_base": base,
            },
            "nosecret": {
                "kind": "telegram",
                "secret_ref": "env:KEEL_UI_TEST_UNSET",
                "chats": {"me": "42"},
                "api_base": base,
            },
        },
    }
    (project / ".keel" / "local").mkdir(exist_ok=True)
    (project / ".keel" / "local" / "connectors.json").write_text(
        json.dumps(document), encoding="utf-8"
    )
    yield state, live, project
    stop()


def test_a_token_is_checked_and_the_outcome_is_remembered(
    telegram_connector: tuple[Any, Client, Path],
) -> None:
    state, live, _ = telegram_connector
    state.reply(
        "getMe",
        200,
        {"ok": True, "result": {"id": 1, "first_name": "Keel Bot", "username": "keel_helper_bot"}},
    )
    status, result = live.post("/api/connectors/check", {"name": "me"})
    assert status == 200 and result["ok"] is True and result["bot"]["username"] == "keel_helper_bot"
    listing = live.get("/api/connectors")[1]
    row = next(c for c in listing["connectors"] if c["name"] == "me")
    assert row["last_check"]["ok"] is True and "keel_helper_bot" in row["last_check"]["note"]
    assert listing["platform"] and isinstance(listing["keychain"], bool)


def test_a_bad_token_and_a_missing_secret_are_plain_answers_never_holding_the_token(
    telegram_connector: tuple[Any, Client, Path],
) -> None:
    state, live, project = telegram_connector
    state.reply("getMe", 401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
    status, result = live.post("/api/connectors/check", {"name": "me"})
    assert status == 200 and result["ok"] is False and "rejected" in result["problem"]
    status, result = live.post("/api/connectors/check", {"name": "nosecret"})
    assert (
        result["ok"] is False
        and "KEEL_UI_TEST_UNSET" in result["problem"]
        and "not set" in result["problem"]
    )
    assert live.post("/api/connectors/check", {"name": "nope"})[0] == 404
    everything = (
        json.dumps([result, live.get("/api/connectors")[1]])
        + (project / ".keel" / "local" / "audit.jsonl").read_text()
    )
    assert FAKE_TOKEN not in everything and "987654321" not in everything


def test_chats_are_listed_for_picking(telegram_connector: tuple[Any, Client, Path]) -> None:
    state, live, _ = telegram_connector
    state.reply(
        "getUpdates",
        200,
        {
            "ok": True,
            "result": [
                {
                    "update_id": 1,
                    "message": {
                        "date": 5,
                        "chat": {"id": 77, "type": "private", "first_name": "Asha"},
                    },
                }
            ],
        },
    )
    status, result = live.post("/api/connectors/discover", {"name": "me"})
    assert status == 200 and result["chats"] == [
        {"id": "77", "type": "private", "title": "Asha", "username": None}
    ]
    state.reply("getUpdates", 409, {"ok": False, "error_code": 409})
    assert "webhook" in live.post("/api/connectors/discover", {"name": "me"})[1]["problem"]


def test_a_test_message_goes_to_a_chosen_target_and_is_logged_without_its_text(
    telegram_connector: tuple[Any, Client, Path],
) -> None:
    state, live, project = telegram_connector
    status, result = live.post("/api/connectors/test", {"name": "me", "to": "me"})
    assert (
        status == 200 and result["ok"] is True
    )  # works although sending is off: it is the person's click
    method, payload = state.calls[-1]
    assert (
        method == "sendMessage"
        and payload["chat_id"] == "42"
        and "Test message from Keel" in payload["text"]
    )
    assert live.post("/api/connectors/test", {"name": "me", "to": "someone-else"})[0] == 400
    log = (project / ".keel" / "local" / "audit.jsonl").read_text()
    assert '"connector_test"' in log and "Test message" not in log and FAKE_TOKEN not in log


def test_a_mail_connection_is_checked_without_sending(
    live: Client, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smtplib

    from tests.unit.test_connector_checks import FakeSMTP

    FakeSMTP.log, FakeSMTP.reject, FakeSMTP.unreachable = [], False, False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("KEEL_UI_MAIL_PW", "pw-for-test")
    document = {
        "schema_version": 0,
        "outbound": "off",
        "connectors": {
            "mail": {
                "kind": "email",
                "host": "mail.example.com",
                "from": "me@example.com",
                "username": "me",
                "secret_ref": "env:KEEL_UI_MAIL_PW",
                "recipients": {"me": "me@example.com"},
            }
        },
    }
    (project / ".keel" / "local").mkdir(exist_ok=True)
    (project / ".keel" / "local" / "connectors.json").write_text(
        json.dumps(document), encoding="utf-8"
    )
    result = live.post("/api/connectors/check", {"name": "mail"})[1]
    assert (
        result["ok"] is True
        and "logged in" in result["note"]
        and FakeSMTP.log[-2:] == ["noop", "quit"]
    )
    row = next(c for c in live.get("/api/connectors")[1]["connectors"] if c["name"] == "mail")
    assert row["host"] == "mail.example.com" and "me@example.com" not in json.dumps(row)
    FakeSMTP.reject = True
    assert (
        "rejected the login" in live.post("/api/connectors/check", {"name": "mail"})[1]["problem"]
    )


def test_a_setup_can_be_checked_before_it_is_saved(
    telegram_connector: tuple[Any, Client, Path],
) -> None:
    state, live, project = telegram_connector
    base = (project / ".keel" / "local" / "connectors.json").read_text()
    api_base = json.loads(base)["connectors"]["me"]["api_base"]
    draft = {
        "kind": "telegram",
        "secret_env": "KEEL_UI_TEST_TOKEN",  # secret-scan: allow
        "targets": {},
        "api_base": api_base,
    }
    state.reply(
        "getMe",
        200,
        {"ok": True, "result": {"id": 1, "first_name": "Draft Bot", "username": "draft_bot"}},
    )
    status, result = live.post("/api/connectors/check", {"draft": draft})
    assert status == 200 and result["ok"] is True and result["bot"]["username"] == "draft_bot"
    state.reply(
        "getUpdates",
        200,
        {
            "ok": True,
            "result": [
                {
                    "update_id": 1,
                    "message": {
                        "date": 9,
                        "chat": {"id": 5, "type": "private", "first_name": "Raj"},
                    },
                }
            ],
        },
    )
    assert live.post("/api/connectors/discover", {"draft": draft})[1]["chats"][0]["id"] == "5"
    assert not (
        project / ".keel" / "local" / "connector-checks.json"
    ).exists()  # a draft leaves no record
    assert (
        live.post("/api/connectors/test", {"draft": draft, "to": "me"})[0] == 400
    )  # testing needs a saved connector


def test_targets_are_added_and_removed_without_the_page_seeing_ids(
    telegram_connector: tuple[Any, Client, Path],
) -> None:
    _, live, project = telegram_connector
    status, result = live.post("/api/connectors/targets", {"name": "me", "add": {"team": "-1001"}})
    assert status == 200 and result["targets"] == ["me", "team"]
    saved = json.loads((project / ".keel" / "local" / "connectors.json").read_text())
    assert saved["connectors"]["me"]["chats"] == {"me": "42", "team": "-1001"}
    assert "-1001" not in json.dumps(live.get("/api/connectors")[1])
    assert live.post("/api/connectors/targets", {"name": "me", "remove": ["me"]})[1]["targets"] == [
        "team"
    ]
    assert (
        live.post("/api/connectors/targets", {"name": "me", "add": {"Bad Name": "5"}})[0] == 400
    )  # the schema still decides
    assert live.post("/api/connectors/targets", {"name": "nope", "add": {}})[0] == 404


def test_a_secret_is_reported_found_or_not_never_shown(
    live: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_UI_SECRET_PROBE", FAKE_TOKEN)
    monkeypatch.delenv("KEEL_UI_SECRET_ABSENT", raising=False)
    found = live.get("/api/secrets/status?source=env&name=KEEL_UI_SECRET_PROBE")[1]
    missing = live.get("/api/secrets/status?source=env&name=KEEL_UI_SECRET_ABSENT")[1]
    assert found["found"] is True and missing["found"] is False
    assert FAKE_TOKEN not in json.dumps([found, missing])
    assert live.get("/api/secrets/status?source=env&name=bad%20name")[0] == 400
    assert live.get("/api/secrets/status?source=files&name=X")[0] == 400


def test_the_secrets_page_lists_references_with_their_status_and_never_a_value(
    live: Client, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.helpers import ACCOUNTS, make_item

    from keel.secrets import SecretRef

    monkeypatch.setenv("KEEL_UI_SECRETS_SET", FAKE_TOKEN)
    monkeypatch.delenv("KEEL_UI_SECRETS_GONE", raising=False)
    ws = Workspace.open(project / ".keel")
    ws.create_collection(ACCOUNTS)
    ws.add_item(
        make_item(
            "a",
            fields={"email": "a@example.com", "password": SecretRef("env", "KEEL_UI_SECRETS_SET")},
        )
    )
    ws.add_item(
        make_item(
            "b",
            fields={"email": "b@example.com", "password": SecretRef("env", "KEEL_UI_SECRETS_GONE")},
        )
    )
    status, body = live.get("/api/secrets")
    assert status == 200 and [s["name"] for s in body["secrets"]] == [
        "KEEL_UI_SECRETS_GONE",
        "KEEL_UI_SECRETS_SET",
    ]
    assert [s["found"] for s in body["secrets"]] == [False, True]
    assert body["secrets"][0]["used_by"] == ["test-accounts/b: password"]
    assert FAKE_TOKEN not in json.dumps(body) and "platform" in body and "keychain" in body


# -- quick links ---------------------------------------------------------------------------------------------


def test_quick_links_are_offered_added_pinned_and_reordered(live: Client) -> None:
    assert live.get("/api/pins")[1] == {"installed": False, "pinned": []}
    assert live.post("/api/preset/quick-links", {})[0] == 200
    assert live.get("/api/pins")[1]["installed"] is True
    for item_id, title, url, parent in (
        ("stores", "Stores", None, None),
        ("app-store", "App Store", "https://apps.example.com", "stores"),
        ("tools", "Tools", None, None),
    ):
        args = {
            "collection": "links",
            "id": item_id,
            "title": title,
            "description": f"About {title}",
            **({"url": url} if url else {}),
            **({"parent": parent} if parent else {}),
        }
        assert live.post("/api/call", {"tool": "add_item", "arguments": args})[0] == 200
    assert live.post("/api/pins/order", {"ids": ["tools", "stores"]})[1]["pinned"] == [
        "tools",
        "stores",
    ]
    body = live.get("/api/pins?all=1")[1]
    assert [p["id"] for p in body["pinned"]] == ["tools", "stores"]
    assert body["pinned"][1]["children"][0]["url"] == "https://apps.example.com"
    assert (
        live.post("/api/pins/order", {"ids": ["app-store"]})[0] == 400
    )  # a link inside a group is not pinned on its own
    assert live.post("/api/pins/order", {"ids": "tools"})[0] == 400
    assert [p["id"] for p in live.get("/api/pins")[1]["pinned"]] == ["tools", "stores"]


def test_bookmarks_are_previewed_then_imported_into_quick_links(
    live: Client, project: Path
) -> None:
    live.post("/api/preset/quick-links", {})
    (project / "bm.html").write_text(
        '<DL><p><DT><H3>Tools</H3><DL><p><DT><A HREF="https://build.example.com">Build</A></DL><p><DT><A HREF="file:///etc/hosts">Local</A></DL><p>',
        encoding="utf-8",
    )
    body = {"kind": "bookmarks", "path": "bm.html", "collection": "links"}
    status, preview = live.post("/api/import", body)
    assert status == 200 and len(preview["created"]) == 2 and not preview["problems"]
    assert any("not a web address" in w for w in preview["warnings"])
    assert live.get("/api/pins?all=1")[1]["entries"] == []  # a preview wrote nothing
    assert live.post("/api/import", {**body, "apply": True})[1]["applied"] is True
    entries = live.get("/api/pins?all=1")[1]["entries"]
    assert [e["title"] for e in entries] == ["Tools"] and entries[0]["children"][0][
        "url"
    ] == "https://build.example.com"
    assert live.post("/api/import", {**body, "path": "../outside.html"})[0] == 400


# -- the Controls page: approve, run, start and stop, switch off, remove --------------------------------------


def _write_action(project: Path) -> None:
    folder = project / ".keel" / "actions"
    folder.mkdir(exist_ok=True)
    (folder / "hello.md").write_text(
        "---\ntitle: Hello\ndescription: Says hello.\ntier: read\nrun: hello.py\n---\nShow the greeting.\n"
    )
    (folder / "hello.py").write_text("print('hi')\n")


def test_an_action_is_approved_only_with_the_hash_the_person_read(
    live: Client, project: Path
) -> None:
    _write_action(project)
    [row] = live.get("/api/actions")[1]["actions"]
    assert row["id"] == "hello" and row["status"] == "unapproved"
    one = live.get("/api/actions/one?id=hello")[1]
    assert "print('hi')" in one["review"] and len(one["sha"]) == 64
    assert live.post("/api/actions/approve", {"id": "hello", "sha": "0" * 64})[0] == 409
    assert live.get("/api/actions")[1]["actions"][0]["status"] == "unapproved"
    status, result = live.post("/api/actions/approve", {"id": "hello", "sha": one["sha"]})
    assert status == 200 and result["commands"] == ["created .claude/commands/hello.md"]
    assert live.get("/api/actions")[1]["actions"][0]["status"] == "approved"
    assert (project / ".claude" / "commands" / "hello.md").is_file()


def test_switching_off_and_removing_an_action_from_the_page(live: Client, project: Path) -> None:
    _write_action(project)
    sha = live.get("/api/actions/one?id=hello")[1]["sha"]
    live.post("/api/actions/approve", {"id": "hello", "sha": sha})
    status, result = live.post("/api/actions/switch", {"id": "hello", "on": False})
    assert status == 200 and result["commands"] == ["removed .claude/commands/hello.md"]
    [row] = live.get("/api/actions")[1]["actions"]
    assert row["status"] == "off" and row["off_by_person"] is True and row["runnable"] is False
    assert live.post("/api/actions/run", {"id": "hello"})[0] == 409
    assert live.post("/api/actions/switch", {"id": "hello", "on": "yes"})[0] == 400
    assert live.post("/api/actions/switch", {"id": "hello", "on": True})[1]["status"] == "approved"
    status, result = live.post("/api/actions/remove", {"id": "hello"})
    assert status == 200 and "hello.py" in result["removed"]
    assert live.get("/api/actions")[1]["actions"] == []
    assert not (project / ".keel" / "actions" / "hello.md").exists()
    assert live.post("/api/actions/remove", {"id": "hello"})[0] == 404


def test_an_approved_action_without_arguments_has_a_run_button_that_runs_it(
    live: Client, project: Path
) -> None:
    _write_action(project)
    assert live.get("/api/actions")[1]["actions"][0]["runnable"] is False
    assert live.post("/api/actions/run", {"id": "hello"})[0] == 409  # not approved: nothing runs
    sha = live.get("/api/actions/one?id=hello")[1]["sha"]
    live.post("/api/actions/approve", {"id": "hello", "sha": sha})
    assert live.get("/api/actions")[1]["actions"][0]["runnable"] is True
    status, result = live.post("/api/actions/run", {"id": "hello"})
    assert status == 200 and result["ok"] is True and "hi" in json.dumps(result["output"])
    row = live.get("/api/actions")[1]["actions"][0]
    assert row["runs"] == 1 and row["failures"] == 0


def _add_action(project: Path, name: str, extra: str, script: str) -> None:
    folder = project / ".keel" / "actions"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.md").write_text(
        f"---\ntitle: {name}\ndescription: For the page tests.\ntier: read\nrun: {name}.py\n{extra}---\n"
        "Check the articles first.\n"
    )
    (folder / f"{name}.py").write_text(script)


def _approve(live: Client, name: str) -> None:
    sha = live.get(f"/api/actions/one?id={name}")[1]["sha"]
    assert live.post("/api/actions/approve", {"id": name, "sha": sha})[0] == 200


def test_the_page_runs_an_action_with_the_arguments_a_person_picks(
    live: Client, project: Path
) -> None:
    _add_action(
        project,
        "publish",
        "args: go\narg.go: yes to push\nchoices.go: yes\n",
        "import os\nprint('go=' + os.environ['KEEL_ARG_GO'])\n",
    )
    _approve(live, "publish")
    [row] = live.get("/api/actions")[1]["actions"]
    assert row["runnable"] and row["arg_help"] == {"go": "yes to push"}
    assert row["choices"] == {"go": ["yes"]} and "Check the articles" in row["instructions"]
    status, result = live.post("/api/actions/run", {"id": "publish", "args": {"go": "yes"}})
    assert status == 200 and result["output"] == {"text": "go=yes"}
    assert live.post("/api/actions/run", {"id": "publish", "args": {"go": "no"}})[0] == 400
    assert live.post("/api/actions/run", {"id": "publish", "args": {"go": 1}})[0] == 400


@pytest.mark.skipif(sys.platform == "win32", reason="background actions need macOS or Linux")
def test_the_page_starts_follows_and_stops_a_server(live: Client, project: Path) -> None:
    _add_action(
        project,
        "serve",
        "background: true\n",
        "import time\nprint('http://localhost:4321/', flush=True)\nwhile True:\n    time.sleep(0.1)\n",
    )
    _approve(live, "serve")
    try:
        status, result = live.post("/api/actions/run", {"id": "serve"})
        assert status == 200 and result["output"]["urls"] == ["http://localhost:4321/"]
        [run] = live.get("/api/actions")[1]["runs"]
        assert run["state"] == "running" and run["action"] == "serve"
        assert "localhost:4321" in live.get(f"/api/actions/log?key={run['key']}")[1]["text"]
        assert live.get("/api/actions/log?key=../../config")[0] == 404
        assert live.post("/api/actions/stop", {"id": "serve"})[0] == 200
        assert live.get("/api/actions")[1]["runs"][0]["state"] == "stopped"
        assert live.post("/api/actions/stop", {"id": "serve"})[0] == 409
    finally:
        live.post("/api/actions/stop", {"id": "serve"})


def test_a_long_run_does_not_hold_up_the_rest_of_the_page(live: Client, project: Path) -> None:
    started, release = project / "started", project / "release"
    _add_action(
        project,
        "slow",
        "",
        "import pathlib, time\n"
        f"pathlib.Path({str(started)!r}).write_text('')\n"
        "for _ in range(200):\n"
        f"    if pathlib.Path({str(release)!r}).exists():\n        break\n"
        "    time.sleep(0.05)\n",
    )
    _approve(live, "slow")
    running = threading.Thread(target=lambda: live.post("/api/actions/run", {"id": "slow"}))
    running.start()
    try:
        for _ in range(200):
            if started.exists():
                break
            time.sleep(0.05)
        status, _ = live.post("/api/actions/switch", {"id": "slow", "on": False})
        assert status == 200 and running.is_alive()
    finally:
        release.write_text("")
        running.join(timeout=15)


def test_the_page_switches_a_skill(live: Client, project: Path) -> None:
    folder = project / ".claude" / "skills" / "release"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\ndescription: Releases.\n---\n")
    [skill] = live.get("/api/actions")[1]["skills"]
    assert skill["name"] == "release" and skill["state"] == "on"
    assert live.post("/api/skills/switch", {"name": "release", "on": False})[0] == 200
    assert live.get("/api/actions")[1]["skills"][0]["off_by_person"] is True
    assert live.post("/api/skills/switch", {"name": "nope", "on": False})[0] == 404


def test_projects_say_when_they_were_last_committed_to(
    live: Client, project: Path, git_identity: None
) -> None:
    make_repo(project / "projects" / "active")
    (project / "projects" / "plain").mkdir(parents=True)
    live.post("/api/projects/track", {"paths": ["projects/active", "projects/plain"]})
    rows = {r["id"]: r for r in live.get("/api/projects")[1]["projects"]}
    assert rows["active"]["last_commit"] > 0 and rows["plain"]["last_commit"] == 0


def test_a_browser_that_hangs_up_early_is_not_an_error(
    live: Client, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def slow(*_: Any) -> dict[str, Any]:
        time.sleep(0.2)
        return {"filler": "x" * 2_000_000}

    monkeypatch.setitem(ui_server.GET_ROUTES, "/api/reports", slow)
    with socket.create_connection(("127.0.0.1", live.port)) as raw:
        raw.sendall(
            f"GET /api/reports HTTP/1.1\r\nHost: 127.0.0.1:{live.port}\r\n"
            f"Cookie: {live.cookie}\r\nX-Keel: 1\r\n\r\n".encode()
        )
        # close with a reset, as a cancelled request does
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    time.sleep(0.8)
    assert "Traceback" not in capsys.readouterr().err
    assert live.get("/api/reports")[0] == 200


def test_a_kept_connection_that_is_dropped_is_not_an_error(
    live: Client, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = socket.create_connection(("127.0.0.1", live.port))
    raw.sendall(
        f"GET /api/reports HTTP/1.1\r\nHost: 127.0.0.1:{live.port}\r\n"
        f"Cookie: {live.cookie}\r\nX-Keel: 1\r\n\r\n".encode()
    )
    assert raw.recv(65536).startswith(b"HTTP/1.1 200")
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    raw.close()
    time.sleep(0.3)
    assert "Traceback" not in capsys.readouterr().err


def test_a_description_is_drawn_as_markdown_and_never_as_html(live: Client) -> None:
    text = "## Why\n\n- one\n- two\n\n<img src=x> [bad](javascript:alert(1))"
    status, drawn = live.post("/api/render", {"markdown": text})
    assert status == 200
    assert "<h2>Why</h2>" in drawn["html"] and "<li>two</li>" in drawn["html"]
    assert "<img" not in drawn["html"] and "href" not in drawn["html"]
    assert live.post("/api/render", {"markdown": 5})[0] == 400
    assert live.post("/api/render", {"markdown": "x"}, api_header=False)[0] == 403


def test_the_page_scripts_share_one_scope_so_no_name_is_declared_twice() -> None:
    """A second top-level `const` of the same name stops a whole script from loading, and no unit test sees it."""
    static = Path(ui_server.__file__).parent / "static"
    declared: dict[str, str] = {}
    for script in sorted(static.glob("*.js")):
        for name in re.findall(
            r"(?m)^(?:const|let|async function|function|class) (\w+)", script.read_text()
        ):
            assert name not in declared, f"{name} is in both {declared.get(name)} and {script.name}"
            declared[name] = script.name


def test_two_pages_open_at_once_keep_their_own_sign_in(tmp_path: Path) -> None:
    for name in ("one", "two"):
        Workspace.init(tmp_path / name, name)
    for first in serve(tmp_path / "one", tmp_path):
        for second in serve(tmp_path / "two", tmp_path):
            names = {first.cookie.split("=")[0], second.cookie.split("=")[0]}
            assert len(names) == 2
