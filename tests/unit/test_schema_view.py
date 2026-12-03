from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import ACCOUNTS

from keel.presets import install_tracker
from keel.schema_view import FIELD_TYPES, ITEM_PROPERTIES, schema_of
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Schema test")
    workspace.create_collection(ACCOUNTS)
    install_tracker(workspace, definition_of_done=True)
    return workspace


def test_a_collection_with_a_workflow_lists_states_with_their_next_states(ws: Workspace) -> None:
    [todos] = schema_of(ws, "todos")["collections"]
    assert todos["id"] == "todos" and todos["workflow"] == "todo"
    states = {s["id"]: s for s in todos["states"]}
    initial = [s for s in todos["states"] if s["initial"]]
    assert len(initial) == 1 and states[initial[0]["id"]]["next"]
    flow = ws.get_workflow("todo")
    assert states["open"]["next"] == flow.next_states("open")
    assert any(s["final"] for s in todos["states"])


def test_rules_on_moves_are_listed_as_requirements(ws: Workspace) -> None:
    [todos] = schema_of(ws, "todos")["collections"]
    gated = [m for m in todos["moves"] if m["requires"]]
    assert gated and all(isinstance(r, str) for m in gated for r in m["requires"])


def test_fields_say_their_type_and_whether_they_are_required(ws: Workspace) -> None:
    [accounts] = schema_of(ws, "test-accounts")["collections"]
    names = {f["name"]: f for f in accounts["fields"]}
    assert names["email"]["type"] in FIELD_TYPES and "required" in names["email"]
    assert accounts["workflow"] is None and accounts["states"] == [] and accounts["moves"] == []


def test_every_collection_has_a_ready_to_adapt_add_example(ws: Workspace) -> None:
    for collection in schema_of(ws)["collections"]:
        example = collection["example"]
        assert example["cli"].startswith(f"keel add {collection['id']} ")
        assert example["tool"]["collection"] == collection["id"]
        assert {"id", "title", "description"} <= set(example["tool"])


def test_the_result_names_the_item_properties_and_field_types(ws: Workspace) -> None:
    result = schema_of(ws)
    assert result["item_properties"] == list(ITEM_PROPERTIES) and result["field_types"] == dict(
        FIELD_TYPES
    )
    assert {c["id"] for c in result["collections"]} >= {"todos", "rcas", "test-accounts"}


def test_an_unknown_collection_is_refused_with_the_valid_ids(ws: Workspace) -> None:
    with pytest.raises(Exception) as caught:
        schema_of(ws, "nope")
    assert "known collections" in str(caught.value)


def test_the_tool_is_read_only_and_accepts_a_title(ws: Workspace) -> None:
    box = Toolbox(ws, read_only=True)
    assert "get_schema" in {t.name for t in box.tools()}
    assert box.call("get_schema", {"collection": "Todos"})["collections"][0]["id"] == "todos"
    with pytest.raises(ToolError):
        box.call("get_schema", {"collection": "Not Valid!"})


def test_an_unknown_field_error_lists_the_fields_the_collection_defines(ws: Workspace) -> None:
    box = Toolbox(ws)
    with pytest.raises(ToolError) as caught:
        box.call(
            "add_item",
            {
                "collection": "todos",
                "id": "x",
                "title": "X",
                "description": "x",
                "fields": {"nope": 1},
            },
        )
    message = str(caught.value)
    assert (
        "not defined by collection todos" in message
        and "defined: " in message
        and "priority" in message
    )
