"""The Hooks page's API: one list, a try that runs nothing, ready-made ones added unapproved, and one pause."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.ui.test_server import Client, serve

from keel import actions, hooks
from keel.presets import install_tracker
from keel.store import Workspace
from keel.ui.server import STATIC


@pytest.fixture(autouse=True)
def own_pause(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests pause every hook: never in a Keel folder that anyone else reads, even when one is set."""
    monkeypatch.setenv("KEEL_HOME", str(tmp_path_factory.mktemp("hooks-home")))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    ws = Workspace.init(tmp_path / "proj" / ".keel", "Hooks page")
    install_tracker(ws)
    return ws.root


@pytest.fixture
def live(root: Path) -> Iterator[Client]:
    yield from serve(root, root.parent)


def test_add_read_approve_try_pause_and_switch(live: Client, root: Path) -> None:
    status, page = live.get("/api/hooks")
    assert status == 200 and page["rows"] == [] and not page["paused"]
    starters = {s["id"]: s for s in page["starters"]}
    assert "log-edits" in starters and "daily" not in starters  # only what listens to something
    assert not starters["log-edits"]["added"]

    assert live.post("/api/hooks/add", {"id": "log-edits"})[0] == 200
    (row,) = live.get("/api/hooks")[1]["rows"]
    assert (row["event"], row["status"], row["fired"]) == (
        "claude:post_tool_use",
        "unapproved",
        0,
    )
    assert live.post("/api/hooks/add", {"id": "log-edits"})[0] == 409
    assert live.post("/api/hooks/add", {"id": "../x"})[0] == 404

    one = live.get("/api/actions/one?id=log-edits")[1]
    assert "log.py" in one["review"]
    assert live.post("/api/actions/approve", {"id": "log-edits", "sha": one["sha"]})[0] == 200
    assert (root.parent / ".claude" / "settings.local.json").is_file()

    tried = live.get("/api/hooks/test?event=claude:post_tool_use")[1]
    assert tried["actions"][0]["would_run"]
    assert not (root / "local" / "edits.log").exists()
    assert live.get("/api/hooks/test?event=nope")[0] == 400

    assert live.post("/api/hooks/pause", {"on": False})[1]["paused"] and hooks.paused()
    assert live.get("/api/hooks")[1]["paused"]
    assert not live.post("/api/hooks/pause", {"on": True})[1]["paused"]
    assert live.post("/api/hooks/pause", {})[0] == 400

    assert live.post("/api/actions/switch", {"id": "log-edits", "on": False})[0] == 200
    assert actions.get(root, "log-edits").status == "off"


def test_the_page_is_wired_in_and_escapes_what_it_shows() -> None:
    assert "/static/hooks.js" in (STATIC / "index.html").read_text(encoding="utf-8")
    assert '["hooks", "Hooks"]' in (STATIC / "app.js").read_text(encoding="utf-8")
    script = (STATIC / "hooks.js").read_text(encoding="utf-8")
    assert "esc(r.title)" in script and "esc(one.review" in script
