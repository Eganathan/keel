"""Keel on the phone: only by the owner's address, only a phone that was added, and only what a phone may do."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from keel.errors import ValidationError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.ui import remote
from keel.ui.server import build_server

HOST = "mac.example.ts.net"


class Site:
    def __init__(self, port: int, token: str) -> None:
        self.port, self.token = port, token

    def ask(
        self, method: str, path: str, *, host: str = HOST, cookie: str = "", body: Any = None
    ) -> tuple[int, dict[str, str], str]:
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": host, "X-Keel": "1", "Cookie": cookie}
        data = None
        if isinstance(body, dict):
            data, headers["Content-Type"] = json.dumps(body), "application/json"
        elif isinstance(body, str):
            data, headers["Content-Type"] = body, "application/x-www-form-urlencoded"
        link.request(method, path, body=data, headers=headers)
        answer = link.getresponse()
        got = answer.status, dict(answer.getheaders()), answer.read().decode("utf-8", "replace")
        link.close()
        return got

    def add(self) -> str:
        code = remote.invite().partition("c=")[2]
        status, headers, _ = self.ask("POST", "/pair", body=urlencode({"c": code, "name": "Mine"}))
        assert status == 303
        assert all(
            word in headers["Set-Cookie"] for word in ("HttpOnly", "Secure", "SameSite=Strict")
        )
        return headers["Set-Cookie"].split(";")[0]


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    install_tracker(Workspace.init(tmp_path / ".keel", "Test"))
    server, token = build_server(tmp_path / ".keel", tmp_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Site(server.server_port, token)
    server.shutdown()
    server.server_close()


def test_without_an_address_only_this_computer_is_answered(site: Site) -> None:
    assert site.ask("GET", "/")[0] == 403 and site.ask("GET", "/pair")[0] == 403
    with pytest.raises(ValidationError):
        remote.invite()
    for bad in ("http://a.example", "https://a.example/x", "https://u@a.example", "https://a b"):
        with pytest.raises(ValidationError):
            remote.set_address(bad)


def test_a_phone_is_added_once_and_can_be_taken_away(site: Site) -> None:
    remote.set_address(f"https://{HOST}/")
    assert site.ask("GET", "/api/state")[0] == 401 and site.ask("GET", "/static/app.js")[0] == 401
    link = remote.invite()
    path = link.removeprefix(f"https://{HOST}")
    assert "Add this phone" in site.ask("GET", path)[2]
    assert "Add this phone" in site.ask("GET", path)[2]  # looking at the link does not use it up
    cookie = site.add()  # a newer link replaces the older
    assert "not added" in site.ask("GET", path)[2]
    assert site.ask("POST", "/pair", body=path.partition("?")[2])[0] == 401
    assert site.ask("GET", "/api/state", cookie=cookie)[0] == 200
    assert site.ask("GET", "/api/state", cookie=cookie[:-1] + "_")[0] == 401
    saved = (remote._path()).read_text(encoding="utf-8")
    assert cookie.partition(".")[2] not in saved and "Mine" in saved
    remote.act({"act": "remove", "id": remote.view(1)["devices"][0]["id"]})
    assert site.ask("GET", "/api/state", cookie=cookie)[0] == 401


def test_the_two_ways_in_do_not_mix(site: Site) -> None:
    remote.set_address(f"https://{HOST}")
    cookie, here = site.add(), f"127.0.0.1:{site.port}"
    assert site.ask("GET", f"/?t={site.token}")[0] == 401  # this computer's link, by the tunnel
    assert site.ask("GET", "/api/state", cookie=f"keel{site.port}={site.token}")[0] == 401
    assert site.ask("GET", "/api/state", host=here, cookie=cookie)[0] == 401
    assert site.ask("GET", "/api/state", host="evil.example", cookie=cookie)[0] == 403


def test_what_a_phone_may_do(site: Site) -> None:
    remote.set_address(f"https://{HOST}")
    cookie = site.add()

    def call(tool: str, **arguments: Any) -> int:
        body = {"tool": tool, "arguments": arguments}
        return site.ask("POST", "/api/call", cookie=cookie, body=body)[0]

    assert call("search", query="x") == 200
    assert call("move_item", collection="todos", id="none", state="open") != 403
    assert call("send_message", text="x") == 403 and call("draft_action") == 403
    for path in ("/api/phone", "/api/secrets", "/api/fs", "/api/addons", "/api/hooks"):
        assert site.ask("GET", path, cookie=cookie)[0] == 403, path
    for path in ("/api/phone", "/api/crew/may", "/api/crew/ship", "/api/pulls/merge", "/api/fs"):
        assert site.ask("POST", path, cookie=cookie, body={})[0] in {403, 404}, path
    everything = {"id": "one", "everything": True}
    assert site.ask("POST", "/api/crew/permit", cookie=cookie, body=everything)[0] == 403


def test_every_route_a_phone_has_exists() -> None:
    from keel.ui import server

    assert remote.GET - set(server.GET_ROUTES) == {"/api/server"}
    assert not remote.POST - set(server.POST_ROUTES)


@pytest.mark.parametrize(
    ("installed", "state", "served", "step"),
    [
        (False, {}, {}, "install"),
        (True, {}, {}, "start"),
        (True, {"BackendState": "NeedsLogin"}, {}, "sign-in"),
        (True, {"BackendState": "Running"}, {}, "serve"),
        (True, {"BackendState": "Running"}, "http://127.0.0.1:9999", "serve"),
        (True, {"BackendState": "Running"}, "http://127.0.0.1:8765", "ready"),
    ],
)
def test_the_phone_page_knows_what_is_done_already(
    monkeypatch: pytest.MonkeyPatch, installed: bool, state: Any, served: Any, step: str
) -> None:
    site = {"Web": {"mac.example.ts.net:443": {"Handlers": {"/": {"Proxy": served}}}}}
    monkeypatch.setattr(remote, "_tailscale", lambda: "tailscale" if installed else "")
    monkeypatch.setattr(remote, "_ask", lambda *line: site if "serve" in line and served else state)
    found = remote.way(8765)
    assert found["step"] == step
    assert found["address"] == ("https://mac.example.ts.net" if step == "ready" else "")
