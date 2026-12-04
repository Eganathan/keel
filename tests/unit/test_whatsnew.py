from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel import __version__, whatsnew
from keel.briefing_text import render
from keel.cli import main
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox
from keel.whatsnew import BASELINE, SEEN, notes_between, releases, whats_new

LOG = """# Changelog

## Unreleased

- Not released yet. Left out.

## [0.3.0] - 2027-02-01

- New thing three. More words that do not matter.
- Other thing three.

## [0.2.0] - 2027-01-01

- Thing two, which has a long
  second line. And a second sentence.

## [0.1.0a1] - 2026-12-03

- First.
"""


def test_releases_are_read_newest_first_with_one_sentence_per_bullet() -> None:
    found = releases(LOG)
    assert [v for v, _ in found] == ["0.3.0", "0.2.0", "0.1.0a1"]
    assert found[0][1] == ["New thing three.", "Other thing three."]
    assert found[1][1] == ["Thing two, which has a long second line."]


def test_notes_cover_every_release_after_the_one_seen() -> None:
    assert notes_between("0.2.0", "0.3.0", LOG) == ["New thing three.", "Other thing three."]
    assert notes_between("0.1.0a1", "0.3.0", LOG)[0].startswith("0.3.0: New thing three.")
    assert len(notes_between("0.1.0a1", "0.3.0", LOG)) == 3
    assert (
        notes_between("0.1.0a1", "9.9.9", LOG) == []
    )  # a version not in the changelog says nothing


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setattr(whatsnew, "changelog_text", lambda: LOG)
    monkeypatch.setattr(whatsnew, "__version__", "0.3.0")
    workspace = Workspace.init(tmp_path / ".keel", "W")
    install_tracker(workspace)
    return workspace


def seen(ws: Workspace) -> str | None:
    path = ws.root / SEEN
    return json.loads(path.read_text())["version"] if path.exists() else None


def test_a_new_workspace_is_told_nothing_and_remembers_the_version(ws: Workspace) -> None:
    assert whats_new(ws) is None
    assert seen(ws) == "0.3.0"


def test_a_workspace_with_work_and_no_record_sees_what_came_after_the_baseline(
    ws: Workspace,
) -> None:
    ws.add_item(make_item("a", collection="todos", title="A", fields={}))
    news = whats_new(ws)
    assert news is not None and news["from"] == BASELINE and news["to"] == "0.3.0"
    assert len(news["notes"]) == 3
    assert whats_new(ws) is None  # shown once
    assert seen(ws) == "0.3.0"


def test_after_an_upgrade_the_notes_come_once(ws: Workspace) -> None:
    ws.add_item(make_item("a", collection="todos", title="A", fields={}))
    (ws.root / "local").mkdir(exist_ok=True)
    (ws.root / SEEN).write_text(json.dumps({"version": "0.2.0"}))
    news = whats_new(ws, record=False)
    assert news is not None and news["notes"] == ["New thing three.", "Other thing three."]
    assert seen(ws) == "0.2.0"  # not recorded when asked not to
    assert whats_new(ws) is not None and whats_new(ws) is None


def test_the_briefing_shows_the_notes_and_points_to_setup(ws: Workspace) -> None:
    ws.add_item(make_item("a", collection="todos", title="A", fields={}))
    data = Toolbox(ws, client="hook").call("briefing", {"all_projects": True})
    text = "\n".join(render(data))
    assert "Keel was updated (0.1.0a1 to 0.3.0)" in text and "setup_status" in text
    assert "whats_new" not in Toolbox(ws, client="hook").call("briefing", {"all_projects": True})


def test_the_command_reads_without_recording(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    ws.add_item(make_item("a", collection="todos", title="A", fields={}))
    assert main(["whats-new", "--workspace", str(ws.root), "--since", "0.2.0"]) == 0
    assert "New thing three." in capsys.readouterr().out
    assert seen(ws) is None


def test_the_real_changelog_is_readable() -> None:
    assert __version__ in [v for v, _ in releases(whatsnew.changelog_text())]


def test_a_read_only_server_shows_the_notes_but_writes_nothing(ws: Workspace) -> None:
    ws.add_item(make_item("a", collection="todos", title="A", fields={}))
    box = Toolbox(ws, read_only=True, client="mcp")
    assert "whats_new" in box.call("briefing", {"all_projects": True})
    assert seen(ws) is None


def test_the_command_works_without_a_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KEEL_WORKSPACE", raising=False)
    monkeypatch.setattr(whatsnew, "changelog_text", lambda: LOG)
    monkeypatch.setattr(whatsnew, "__version__", "0.3.0")
    assert main(["whats-new", "--since", "0.2.0"]) == 0
    assert "New thing three." in capsys.readouterr().out
