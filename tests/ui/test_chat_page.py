"""The Chat page and its API: a person sends and stops; an answer's job blocks are cards, never jobs. No model
runs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.ui.test_server import Client, serve

from keel import chat, crew, crew_log
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    install_tracker(Workspace.init(project / ".keel", "Live"))
    return project


@pytest.fixture
def live(root: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:
    monkeypatch.setattr(chat, "_spawn", lambda ws: 0)  # no model is ever started
    yield from serve(root / ".keel", root)


def test_the_page_is_served_with_its_component(live: Client) -> None:
    index = live.request("GET", "/")[1].decode()
    assert "/static/chat.js" in index
    assert live.request("GET", "/static/chat.js")[0] == 200
    components = live.request("GET", "/static/components.js")[1].decode()
    for part in ("thread:", "message(", "composer("):
        assert part in components, part


def test_a_message_is_sent_and_stopped_by_the_owner(live: Client, root: Path) -> None:
    assert live.post("/api/chat/send", {"text": "hi", "model": "haiku"}, api_header=False)[0] == 403
    assert live.post("/api/chat/send", {"text": "hi", "model": "haiku"})[0] == 200
    seen = live.get("/api/chat")[1]
    assert seen["status"] == "running" and seen["model"] == "haiku"
    assert [r["text"] for r in seen["rows"]] == ["hi"]
    assert live.post("/api/chat/send", {"text": "again", "model": "haiku"})[0] == 409
    assert live.post("/api/chat/stop", {})[0] == 200
    assert live.post("/api/chat/stop", {})[0] == 409
    assert live.get("/api/chat?since=1")[1]["rows"][0]["who"] == "keel"


def test_an_answer_carries_cards_and_makes_no_job(live: Client, root: Path) -> None:
    ws = Workspace.open(root / ".keel")
    said = "**Do this.**\n\nJOB: nowhere fix\nGoal: add a clock\nEND JOB"
    crew_log.add(ws.root, chat.LOG, "chat", said, model="sonnet")
    row = live.get("/api/chat")[1]["rows"][0]
    assert "<strong>Do this.</strong>" in row["html"] and "JOB" not in row["html"]
    assert row["model"] == "sonnet"
    assert row["jobs"] == [
        {"project": "nowhere", "flow": "quick", "prompt": "Goal: add a clock", "known": False}
    ]
    assert not ws.list_items(crew.TODOS)
