from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.helpers import make_item

from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Batch test")
    install_tracker(workspace)
    return workspace


@pytest.fixture
def box(ws: Workspace) -> Toolbox:
    return Toolbox(ws, client="test")


def add(name: str, **extra: Any) -> dict[str, Any]:
    arguments = {"collection": "todos", "id": name, "title": name.title(), "description": "A todo."}
    return {"op": "add_item", "arguments": arguments | extra}


def ids(ws: Workspace) -> list[str]:
    return [i.id for i in ws.list_items("todos")]


def test_every_operation_is_applied_in_order_and_each_result_is_reported(
    box: Toolbox, ws: Workspace
) -> None:
    result = box.call(
        "batch",
        {
            "operations": [
                add("a", fields={"priority": "high"}),
                add("b"),
                {
                    "op": "update_item",
                    "arguments": {"collection": "todos", "id": "a", "title": "Alpha"},
                },
                {
                    "op": "move_item",
                    "arguments": {"collection": "todos", "id": "b", "to_state": "in-progress"},
                },
            ]
        },
    )
    assert result["applied"] is True and result["count"] == 4
    assert [(r["op"], r["id"]) for r in result["results"]] == [
        ("add_item", "a"),
        ("add_item", "b"),
        ("update_item", "a"),
        ("move_item", "b"),
    ]
    assert (
        ws.get_item("todos", "a").title == "Alpha"
        and ws.get_item("todos", "b").state == "in-progress"
    )


def test_a_failing_operation_leaves_nothing_changed_and_names_itself(
    box: Toolbox, ws: Workspace
) -> None:
    ws_before = ids(ws)
    with pytest.raises(ToolError) as caught:
        box.call(
            "batch",
            {
                "operations": [
                    add("a"),
                    add("b"),
                    {
                        "op": "move_item",
                        "arguments": {"collection": "todos", "id": "a", "to_state": "done"},
                    },
                ]
            },
        )
    message = str(caught.value)
    assert "operation 3" in message and "move_item" in message and "nothing was changed" in message
    assert ids(ws) == ws_before == []


def test_a_batch_can_build_on_itself_and_still_roll_back_cleanly(
    box: Toolbox, ws: Workspace
) -> None:
    ws.add_item(
        make_item("old", collection="todos", title="Old", fields={})
    )  # edited by the batch, which then fails
    with pytest.raises(ToolError):
        box.call(
            "batch",
            {
                "operations": [
                    add("parent"),
                    add("child", parent="parent"),
                    {
                        "op": "update_item",
                        "arguments": {"collection": "todos", "id": "old", "title": "Changed"},
                    },
                    {
                        "op": "move_item",
                        "arguments": {
                            "collection": "todos",
                            "id": "old",
                            "to_state": "in-progress",
                        },
                    },
                    add("old"),  # already exists: fails the whole batch
                ]
            },
        )
    assert ids(ws) == ["old"]
    old = ws.get_item("todos", "old")
    assert (
        old.title == "Old" and old.state == "open"
    )  # edit and move undone, state and date included


def test_a_dry_run_validates_everything_and_changes_nothing(box: Toolbox, ws: Workspace) -> None:
    result = box.call("batch", {"operations": [add("a"), add("b")], "dry_run": True})
    assert result["applied"] is False and result["dry_run"] is True and result["count"] == 2
    assert ids(ws) == []
    with pytest.raises(ToolError):
        box.call("batch", {"operations": [add("a"), add("a")], "dry_run": True})


def test_batch_arguments_are_checked_like_the_single_tools(box: Toolbox, ws: Workspace) -> None:
    for bad in (
        [],
        [
            {"op": "delete_item", "arguments": {"collection": "todos", "id": "a"}}
        ],  # not a batchable op
        [
            {
                "op": "add_item",
                "arguments": {
                    "collection": "todos",
                    "id": "Bad Id",
                    "title": "x",
                    "description": "x",
                },
            }
        ],
        [{"op": "add_item"}],
    ):
        with pytest.raises(ToolError):
            box.call("batch", {"operations": bad})
    assert ids(ws) == []


def test_a_collection_title_works_inside_a_batch_and_read_only_hides_the_tool(
    box: Toolbox, ws: Workspace
) -> None:
    box.call(
        "batch",
        {"operations": [add("a") | {"arguments": add("a")["arguments"] | {"collection": "Todos"}}]},
    )
    assert ids(ws) == ["a"]
    assert "batch" not in {t.name for t in Toolbox(ws, read_only=True).tools()}


def test_the_batch_is_audited_once_without_values(box: Toolbox, ws: Workspace) -> None:
    box.call("batch", {"operations": [add("a"), add("b")]})
    lines = (ws.root / "local" / "audit.jsonl").read_text().splitlines()
    assert len(lines) == 1 and '"tool": "batch"' in lines[0] and "A todo" not in lines[0]
