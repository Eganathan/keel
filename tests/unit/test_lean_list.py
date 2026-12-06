"""Reading a list should cost about what the agent asked for. By default `list_items` returns an id, a title and a state
for each item (a row is about a tenth of a full item); `fields` asks for more, `["*"]` for everything, and `get_item`
or `search` reach the detail. A full list of a big collection was thousands of tokens for one call."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    ws = Workspace.init(tmp_path / ".keel", "Lean")
    install_tracker(ws)
    for n in range(30):
        ws.add_item(
            make_item(
                f"t-{n}",
                collection="todos",
                title=f"Todo {n}",
                description="A long description " * 10,
                fields={"priority": "P1"},
            )
        )
    return Toolbox(ws, client="mcp")


def test_the_default_row_is_an_id_a_title_and_a_state(box: Toolbox) -> None:
    result = box.call("list_items", {"collection": "todos"})
    assert result["total"] == 30 and len(result["items"]) == 30
    assert set(result["items"][0]) == {"id", "title", "state"}
    assert "description" not in json.dumps(result)
    assert result["by_state"] == {"open": 30}


def test_fields_ask_for_more_and_a_star_asks_for_everything(box: Toolbox) -> None:
    some = box.call("list_items", {"collection": "todos", "fields": ["priority"]})["items"][0]
    assert some["priority"] == "P1" and "description" not in some
    everything = box.call("list_items", {"collection": "todos", "fields": ["*"]})["items"][0]
    assert {"id", "collection", "title", "description", "state", "fields"} <= set(everything)
    assert everything["fields"]["priority"] == "P1"


def test_the_lean_default_is_a_fraction_of_the_full_list(box: Toolbox) -> None:
    lean = len(json.dumps(box.call("list_items", {"collection": "todos"})))
    full = len(json.dumps(box.call("list_items", {"collection": "todos", "fields": ["*"]})))
    assert lean * 5 < full, (lean, full)


def test_a_child_keeps_its_parent_in_the_lean_row(box: Toolbox) -> None:
    box.call(
        "add_item",
        {"collection": "todos", "id": "kid", "title": "Kid", "description": "d", "parent": "t-1"},
    )
    rows = {
        r["id"]: r
        for r in box.call("list_items", {"collection": "todos", "parent": "t-1"})["items"]
    }
    assert rows["kid"]["parent"] == "t-1"


def test_a_bad_fields_value_is_still_refused(box: Toolbox) -> None:
    with pytest.raises(ToolError):
        box.call("list_items", {"collection": "todos", "fields": ["bad name"]})


def test_an_item_edited_on_disk_is_checked_again_after_it_passed_once(box: Toolbox) -> None:
    """Validation results are remembered by content, so a broken edit must still be caught."""
    from keel.errors import KeelError

    ws = box.workspace
    assert len(ws.list_items("todos")) == 30  # every file passed, and is remembered
    path = next((ws.root / "collections" / "todos" / "items").glob("*.json"))
    document = json.loads(path.read_text(encoding="utf-8"))
    document["state"] = 42  # not allowed by the item schema
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(KeelError):
        ws.list_items("todos")


def test_the_cheap_project_counts_match_the_briefings(tmp_path: Path) -> None:
    from keel.briefing import project_counts
    from keel.presets import install_command_center

    ws = Workspace.init(tmp_path / ".keel", "Counts")
    install_command_center(ws)
    box = Toolbox(ws, client="cli")
    box.call(
        "add_item", {"collection": "projects", "id": "web", "title": "Web", "description": "d"}
    )
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": "a",
            "title": "A",
            "description": "d",
            "fields": {"project": "web"},
        },
    )
    box.call("move_item", {"collection": "todos", "id": "a", "to_state": "in-progress"})
    from_briefing = {
        p["project"]: {"in_flight": p["in_flight"], "open": p["open"]}
        for p in box.call("briefing", {"all_projects": True})["projects"]
    }
    assert project_counts(ws) == from_briefing == {"web": {"in_flight": 1, "open": 0}}


def test_a_changed_item_file_is_read_again_and_an_unchanged_one_is_not(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    import keel.store as store

    ws = box.workspace
    ws.list_items("todos")
    loads: list[str] = []
    real = store.Workspace._load_item

    def counting(self: object, path: Path) -> object:
        loads.append(path.name)
        return real(self, path)  # type: ignore[arg-type]

    monkeypatch.setattr(store.Workspace, "_load_item", counting)
    ws.list_items("todos")
    assert loads == []  # nothing changed, so nothing was read
    box.call("update_item", {"collection": "todos", "id": "t-3", "title": "Renamed"})
    assert {i.id: i.title for i in ws.list_items("todos")}["t-3"] == "Renamed"
    assert loads == ["t-3.json"]  # only the file that changed


def test_the_cheap_checklist_does_not_run_the_doctor_at_all(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It used to run every step and then drop the doctor's, so each briefing ran the doctor twice."""
    import keel.setup as setup

    def boom(*_: object) -> None:
        raise AssertionError("the doctor ran")

    monkeypatch.setattr(setup, "diagnose", boom)
    assert setup.setup_steps(box.workspace, cheap=True)
    with pytest.raises(AssertionError):
        setup.setup_steps(box.workspace)
