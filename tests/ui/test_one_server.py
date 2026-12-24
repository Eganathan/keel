"""One Keel page per profile: a second `keel ui` finds the first and its owner picks which stays."""

from __future__ import annotations

import http.client
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.ui.test_server import Client

from keel import profiles
from keel.ui import running
from keel.ui.server import build_server


class Served:
    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder / ".keel"
        self.server, token = build_server(self.folder, folder, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.state = self.server.state  # type: ignore[attr-defined]
        self.client = Client(self.server.server_address[1], token)
        self.client.login()
        self.port = self.server.server_address[1]

    def stopped(self) -> bool:
        self.thread.join(timeout=5)
        return not self.thread.is_alive()


@pytest.fixture
def start(tmp_path: Path) -> Iterator[object]:
    made: list[Served] = []

    def one(name: str = "a", *, joined: bool = True) -> Served:
        served = Served(tmp_path / name)
        if joined:
            running.join(served.server)
        made.append(served)
        return served

    yield one
    for served in made:
        served.server.shutdown()
        served.server.server_close()


def test_the_first_one_has_nothing_to_ask(start) -> None:  # type: ignore[no-untyped-def]
    first = start()
    assert first.client.get("/api/server")[1] == {"other": None}
    assert (
        running.path(first.folder.parent).stat().st_mode & 0o077 == 0
    )  # the key is the owner's alone


def test_a_second_one_sees_the_first_and_takes_over(start) -> None:  # type: ignore[no-untyped-def]
    first = start("work")
    second = start("home")
    other = second.client.get("/api/server")[1]["other"]
    assert other["port"] == first.port and other["folder"] == str(first.folder.parent)
    assert set(other) == {"port", "folder", "since"}  # never the key
    assert first.client.get("/api/server")[1] == {"other": None}
    assert second.client.post("/api/server/use-here", {})[0] == 200
    assert first.stopped() and first.state.moved
    assert second.client.get("/api/server")[1] == {"other": None}


def test_the_owner_may_keep_the_other_one(start) -> None:  # type: ignore[no-untyped-def]
    first = start("work")
    second = start("home")
    assert second.client.post("/api/server/leave", {})[0] == 200
    assert second.stopped() and not second.state.moved
    assert first.client.get("/api/server")[0] == 200


def test_a_note_left_by_a_dead_server_is_taken_over(start) -> None:  # type: ignore[no-untyped-def]
    first = start("work")
    first.server.shutdown()
    first.server.server_close()
    second = start("home")
    assert second.client.get("/api/server")[1] == {"other": None}
    assert str(second.port) in running.path(second.folder.parent).read_text(encoding="utf-8")


def test_each_profile_has_its_own(start, monkeypatch, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    start("work")
    monkeypatch.setenv("KEEL_HOME", str(tmp_path / "personal"))
    assert start("home").client.get("/api/server")[1] == {"other": None}


def test_two_profiles_sharing_a_keel_home_have_one_each(start, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    for name in ("work", "personal"):
        (tmp_path / name).mkdir()
        profiles.add(name, tmp_path / name, [], [])
    start("work")
    assert start("personal").client.get("/api/server")[1] == {"other": None}


def test_a_server_that_never_joined_asks_nothing(start) -> None:  # type: ignore[no-untyped-def]
    start("work")
    assert start("shot", joined=False).client.get("/api/server")[1] == {"other": None}


def test_only_the_key_in_the_note_stops_a_server(start) -> None:  # type: ignore[no-untyped-def]
    first = start()
    conn = http.client.HTTPConnection("127.0.0.1", first.port, timeout=3)
    conn.request("POST", "/api/keel-ui/quit", headers={"X-Keel-Key": "guess"})
    assert conn.getresponse().status == 403
    conn.close()
    time.sleep(0.2)
    assert first.client.get("/api/server")[0] == 200


def test_use_here_needs_the_page(start) -> None:  # type: ignore[no-untyped-def]
    start("work")
    second = start("home")
    assert second.client.post("/api/server/use-here", {}, api_header=False)[0] == 403


def test_the_note_goes_with_its_server(start) -> None:  # type: ignore[no-untyped-def]
    first = start("work")
    second = start("home")
    running.leave(second.server)  # it never held the note
    assert running.path(first.folder.parent).exists()
    running.leave(first.server)
    assert not running.path(first.folder.parent).exists()
