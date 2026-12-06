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


def _todo(ws: Workspace, item_id: str, priority: str | None, short: str = "x") -> None:
    from tests.helpers import make_item

    from keel.model import FieldValue

    fields: dict[str, FieldValue] = {"project": short}
    if priority is not None:
        fields["priority"] = priority
    ws.add_item(make_item(item_id, collection="todos", title=item_id, fields=fields))


def field(ws: Workspace, name: str) -> dict[str, object]:
    [todos] = schema_of(ws, "todos")["collections"]
    return next(f for f in todos["fields"] if f["name"] == name)


def test_a_short_text_field_with_a_few_values_in_use_shows_them_most_common_first(
    ws: Workspace,
) -> None:
    """How an agent learns a convention nobody wrote down: priority is text, but the workspace says P1, P2, P3."""
    for n, priority in enumerate(["P2", "P1", "P1", "P3", "P1", "P2"]):
        _todo(ws, f"t{n}", priority)
    assert field(ws, "priority")["in_use"] == ["P1", "P2", "P3"]


def test_values_in_use_are_left_out_where_they_would_mislead_or_cost(ws: Workspace) -> None:
    for n in range(4):
        _todo(
            ws, f"u{n}", None, short=f"project-number-{n}-with-a-long-name"
        )  # long and varied: free text, not a vocabulary
    assert "in_use" not in field(ws, "project")
    assert "in_use" not in field(ws, "priority")  # nothing uses it yet
    _todo(ws, "only-one", "P1")
    assert "in_use" not in field(ws, "priority")  # one item is not a convention
    for n, value in enumerate(["a", "b", "c", "d", "e", "f", "g", "h", "i"]):
        _todo(ws, f"v{n}", value)
    assert "in_use" not in field(ws, "priority")  # nine different values: free text


def test_the_schema_command_and_the_guide_show_the_values_in_use(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    from keel.cli import main
    from keel.guide import agent_guide

    for n in range(3):
        _todo(ws, f"g{n}", "P1")
    assert main(["schema", "todos", "--workspace", str(ws.root)]) == 0
    assert "in use: P1" in capsys.readouterr().out
    assert "in use: P1" in agent_guide(ws)
