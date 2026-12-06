"""confirm: work that sat in testing is confirmed live, with the docs it may have made stale named first."""

from __future__ import annotations

from pathlib import Path

import pytest

from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    workspace = Workspace.init(tmp_path / ".keel", "Confirm")
    install_tracker(workspace)
    box = Toolbox(workspace, client="cli")
    for todo, title in (("search-list", "Search list loads"), ("dark-mode", "Dark mode")):
        box.call(
            "add_item", {"collection": "todos", "id": todo, "title": title, "description": "d"}
        )
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "in-progress"})
        box.call(
            "add_item",
            {
                "collection": "changelog",
                "id": f"log-{todo}",
                "title": f"{title} shipped",
                "description": "d",
                "fields": {
                    "todo": todo,
                    "project": "android",
                    "version": "9.1",
                    "status": "testing",
                },
            },
        )
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "testing"})
    box.call(
        "add_item",
        {
            "collection": "changelog",
            "id": "log-old",
            "title": "Old change",
            "description": "d",
            "fields": {"project": "ios", "version": "8.0", "status": "live"},
        },
    )
    box.call(
        "add_item",
        {
            "collection": "releases",
            "id": "r-9-1",
            "title": "Release 9.1",
            "description": "d",
            "fields": {"version": "9.1", "project": "android"},
        },
    )
    box.call("move_item", {"collection": "releases", "id": "r-9-1", "to_state": "testing"})
    return box


def state(box: Toolbox, collection: str, item: str) -> str:
    return str(box.call("get_item", {"collection": collection, "id": item})["state"])


def status(box: Toolbox, item: str) -> str:
    return str(box.call("get_item", {"collection": "changelog", "id": item})["fields"]["status"])


def test_with_nothing_chosen_it_lists_what_waits_and_changes_nothing(box: Toolbox) -> None:
    result = box.call("confirm", {})
    assert result["applied"] is False
    assert {p["id"] for p in result["pending"]} == {"log-search-list", "log-dark-mode"}
    assert status(box, "log-search-list") == "testing"


def test_a_keyword_confirms_the_rows_the_todos_and_nothing_else(box: Toolbox) -> None:
    result = box.call("confirm", {"match": "search"})
    assert result["applied"] is True
    assert [c["changelog"] for c in result["confirmed"]] == ["log-search-list"]
    assert status(box, "log-search-list") == "live" and state(box, "todos", "search-list") == "done"
    assert (
        status(box, "log-dark-mode") == "testing" and state(box, "todos", "dark-mode") == "testing"
    )


def test_a_version_confirms_its_rows_and_the_release(box: Toolbox) -> None:
    result = box.call("confirm", {"version": "9.1"})
    assert len(result["confirmed"]) == 2 and result["releases"] == ["r-9-1"]
    assert state(box, "releases", "r-9-1") == "live"
    assert status(box, "log-dark-mode") == "live"


def test_all_must_be_said_outright(box: Toolbox) -> None:
    assert box.call("confirm", {"all": True})["applied"] is True
    assert box.call("confirm", {})["pending"] == []


def test_a_project_narrows_it(box: Toolbox) -> None:
    assert box.call("confirm", {"project": "ios", "all": True})["confirmed"] == []
    assert status(box, "log-search-list") == "testing"


def test_dry_run_says_what_would_change_and_changes_nothing(box: Toolbox) -> None:
    result = box.call("confirm", {"all": True, "dry_run": True})
    assert result["applied"] is False and len(result["confirmed"]) == 2
    assert status(box, "log-search-list") == "testing"


def test_a_todo_that_cannot_move_is_left_and_reported_not_fatal(box: Toolbox) -> None:
    box.call("move_item", {"collection": "todos", "id": "dark-mode", "to_state": "in-progress"})
    result = box.call("confirm", {"match": "dark"})
    assert status(box, "log-dark-mode") == "live"
    assert result["confirmed"][0]["todo"] is None
    assert any("dark-mode" in note for note in result["notes"])


def test_stale_docs_of_the_confirmed_projects_are_named_first(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    from keel import freshness

    class Doc:
        def to_document(self) -> dict[str, object]:
            return {
                "id": "android-arch",
                "title": "Architecture",
                "project": "android",
                "commits": 4,
                "reason": "4 commits",
            }

    monkeypatch.setattr(
        "keel.tools.stale_docs", lambda ws, project: [Doc()] if project == "android" else []
    )
    assert freshness  # the module the tool reads docs freshness from
    result = box.call("confirm", {"match": "search"})
    assert [d["id"] for d in result["stale_docs"]] == ["android-arch"]
    assert "docs" in result["next"]


def test_a_workspace_without_a_changelog_says_so(tmp_path: Path) -> None:
    plain = Toolbox(Workspace.init(tmp_path / ".keel", "Plain"), client="cli")
    with pytest.raises(ToolError, match="changelog"):
        plain.call("confirm", {})


def test_the_command_lists_and_confirms(box: Toolbox, capsys: pytest.CaptureFixture[str]) -> None:
    from keel.cli import main

    root = str(box.workspace.root)
    assert main(["confirm", "--workspace", root]) == 0
    assert "waiting: log-search-list" in capsys.readouterr().out
    assert main(["confirm", "search", "--workspace", root]) == 0
    assert "confirmed: log-search-list (todo search-list done)" in capsys.readouterr().out
