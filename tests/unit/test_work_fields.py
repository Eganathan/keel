from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.briefing import briefing
from keel.briefing_text import render
from keel.model import Collection
from keel.presets import install_command_center, install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError
from keel.work import WORK_FIELDS, ensure_work_fields


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Work test")
    install_tracker(workspace)
    return workspace


def add(ws: Workspace, name: str, **fields: str) -> None:
    ws.add_item(make_item(name, collection="todos", title=name.title(), fields=dict(fields)))


def names(ws: Workspace, collection: str) -> set[str]:
    return {f.name for f in ws.get_collection(collection).fields}


def test_the_presets_define_the_work_fields_on_todos_and_now(tmp_path: Path, ws: Workspace) -> None:
    wanted = {f.name for f in WORK_FIELDS}
    assert wanted <= names(ws, "todos")
    center = Workspace.init(tmp_path / "cc", "CC")
    install_command_center(center)
    assert wanted <= names(center, "todos") and wanted <= names(center, "now")
    before = names(center, "now")
    install_command_center(center)  # repeatable
    assert names(center, "now") == before


def test_an_existing_workspace_gains_the_fields_without_losing_anything(ws: Workspace) -> None:
    old = Collection(
        "todos", "Todos", "Mine.", workflow="todo", fields=ws.get_collection("todos").fields[:2]
    )
    ws.root.joinpath("collections/todos/collection.json").write_text(json.dumps(old.to_document()))
    add(ws, "a", priority="high")
    added = ensure_work_fields(ws)
    assert added == {"todos": [f.name for f in WORK_FIELDS]}
    assert ws.get_item("todos", "a").fields["priority"] == "high"
    assert ensure_work_fields(ws) == {}  # nothing left to add


def test_where_filters_on_a_field_value_or_on_set_and_unset(ws: Workspace) -> None:
    add(ws, "a", assignee="human")
    add(ws, "b", assignee="agent", blocked_on="the design")
    add(ws, "c")
    box = Toolbox(ws)

    def ids(where: dict[str, str]) -> list[str]:
        return [
            i["id"]
            for i in box.call("list_items", {"collection": "todos", "where": where})["items"]
        ]

    assert ids({"assignee": "human"}) == ["a"]
    assert ids({"assignee": "*"}) == ["a", "b"] and ids({"blocked_on": "*"}) == ["b"]
    assert ids({"assignee": "!"}) == ["c"]
    assert ids({"assignee": "agent", "blocked_on": "*"}) == ["b"]  # every condition must hold
    with pytest.raises(ToolError) as caught:
        box.call("list_items", {"collection": "todos", "where": {"nope": "x"}})
    assert "not a field of todos" in str(caught.value) and "assignee" in str(caught.value)


def test_the_briefing_lists_what_waits_on_a_person(ws: Workspace) -> None:
    add(ws, "a", assignee="human")
    add(ws, "b", blocked_on="the design review")
    add(ws, "c", assignee="agent")
    data = briefing(ws, None)
    waiting = {w["id"]: w["why"] for w in data["waiting"]}
    assert waiting == {"a": "for you", "b": "blocked on the design review"}
    text = "\n".join(render(data))
    assert "Waiting on you" in text and "todos/a" in text and "blocked on the design review" in text
    assert "todos/c" not in text.split("Waiting on you")[1]


def test_nothing_waiting_means_no_section(ws: Workspace) -> None:
    add(ws, "a", assignee="agent")
    assert "waiting" not in briefing(ws, None)
    assert "Waiting on you" not in "\n".join(render(briefing(ws, None)))
