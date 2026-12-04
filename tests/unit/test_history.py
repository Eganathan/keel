from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "History")
    install_tracker(workspace)
    workspace.add_item(make_item("a", collection="todos", title="A", fields={}))
    workspace.add_item(make_item("b", collection="todos", title="B", fields={}))
    return workspace


def test_writes_record_the_actor_and_history_filters_them(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_ACTOR", "alice")
    Toolbox(ws, client="cli").call(
        "move_item", {"collection": "todos", "id": "a", "to_state": "in-progress"}
    )
    monkeypatch.setenv("KEEL_ACTOR", "bob")
    Toolbox(ws, client="cli").call("update_item", {"collection": "todos", "id": "b", "title": "B2"})
    box = Toolbox(ws, client="cli")

    everything = box.call("get_history", {})
    assert [e["actor"] for e in everything["entries"]] == ["bob", "alice"]  # newest first
    only_a = box.call("get_history", {"collection": "todos", "id": "a"})
    assert [(e["tool"], e["actor"]) for e in only_a["entries"]] == [("move_item", "alice")]
    assert box.call("get_history", {"actor": "bob"})["total"] == 1


def test_history_never_holds_values_and_an_id_needs_a_collection(ws: Workspace) -> None:
    box = Toolbox(ws, client="cli")
    box.call("update_item", {"collection": "todos", "id": "a", "title": "Distinct-title-xyz"})
    assert "Distinct-title-xyz" not in str(box.call("get_history", {}))
    with pytest.raises(ToolError):
        box.call("get_history", {"id": "a"})


def test_older_entries_without_an_actor_fall_back_to_the_client(ws: Workspace) -> None:
    log = ws.root / "local" / "audit.jsonl"
    log.parent.mkdir(exist_ok=True)
    log.write_text(
        '{"time":"t","tool":"add_item","ok":true,"collection":"todos","item":"a","client":"mcp"}\nnot json\n'
    )
    box = Toolbox(ws, client="cli")
    assert box.call("get_history", {"actor": "mcp"})["total"] == 1


def test_history_is_a_cli_command(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    Toolbox(ws, client="cli").call(
        "move_item", {"collection": "todos", "id": "a", "to_state": "in-progress"}
    )
    assert main(["history", "todos", "a", "--workspace", str(ws.root)]) == 0
    out = capsys.readouterr().out
    assert "move_item todos/a" in out and "git checkout" in out


def test_the_git_hint_follows_where_the_workspace_history_lives(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    where = ["history", "--workspace", str(ws.root)]
    assert main(where) == 0
    assert (
        "git checkout -- .keel/<path>" in capsys.readouterr().out
    )  # inside the project's repository
    (ws.root / ".git").mkdir()  # a repository of its own at .keel
    assert main(where) == 0
    assert "git -C .keel checkout -- <path>" in capsys.readouterr().out
