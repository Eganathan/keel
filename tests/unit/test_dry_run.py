from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    (tmp_path / "projects" / "android").mkdir(parents=True)
    workspace = Workspace.init(tmp_path / ".keel", "Dry")
    install_tracker(workspace, definition_of_done=True)
    workspace.add_item(make_item("a", collection="todos", title="A", fields={}))
    return workspace


def audit_lines(ws: Workspace) -> int:
    log = ws.root / "local" / "audit.jsonl"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_a_dry_add_reports_the_result_and_writes_nothing(ws: Workspace) -> None:
    box = Toolbox(ws, client="cli")
    before = audit_lines(ws)
    result = box.call(
        "add_item",
        {"collection": "todos", "id": "new", "title": "New", "description": "d", "dry_run": True},
    )
    assert result["dry_run"] and result["would_succeed"] and result["result"]["id"] == "new"
    assert [i.id for i in ws.list_items("todos")] == ["a"]
    assert audit_lines(ws) == before  # nothing was written, so nothing is audited


def test_a_dry_refusal_is_the_real_refusal_and_changes_nothing(ws: Workspace) -> None:
    box = Toolbox(ws, client="cli")
    box.call("move_item", {"collection": "todos", "id": "a", "to_state": "in-progress"})
    with pytest.raises(ToolError, match="changelog"):  # the definition-of-done rule
        box.call(
            "move_item", {"collection": "todos", "id": "a", "to_state": "testing", "dry_run": True}
        )
    assert ws.get_item("todos", "a").state == "in-progress"
    ws.add_item(make_item("b", collection="todos", title="B", fields={}))
    ok = box.call(
        "move_item", {"collection": "todos", "id": "b", "to_state": "in-progress", "dry_run": True}
    )
    assert ok["would_succeed"] and ws.get_item("todos", "b").state == "open"


def test_a_dry_update_leaves_the_item_as_it_was(ws: Workspace) -> None:
    box = Toolbox(ws, client="cli")
    shown = box.call(
        "update_item", {"collection": "todos", "id": "a", "title": "Changed", "dry_run": True}
    )
    assert shown["result"]["title"] == "Changed" and ws.get_item("todos", "a").title == "A"


def test_a_dry_run_respects_claims_and_validation(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_ACTOR", "alice")
    Toolbox(ws, client="cli").call("claim_item", {"collection": "todos", "id": "a"})
    monkeypatch.setenv("KEEL_ACTOR", "bob")
    with pytest.raises(ToolError, match="claimed"):
        Toolbox(ws, client="cli").call(
            "update_item", {"collection": "todos", "id": "a", "title": "Mine", "dry_run": True}
        )
    with pytest.raises(ToolError):
        Toolbox(ws, client="cli").call(
            "add_item",
            {
                "collection": "todos",
                "id": "Bad Id",
                "title": "t",
                "description": "d",
                "dry_run": True,
            },
        )


def test_a_dry_run_never_registers_a_project(ws: Workspace) -> None:
    ws.set_projects("projects", auto=True)
    box = Toolbox(ws, client="cli")
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": "x",
            "title": "X",
            "description": "d",
            "fields": {"project": "android"},
            "dry_run": True,
        },
    )
    assert ws.list_items("projects") == []
    box.call(
        "batch",
        {
            "dry_run": True,
            "operations": [
                {
                    "op": "add_item",
                    "arguments": {
                        "collection": "todos",
                        "id": "y",
                        "title": "Y",
                        "description": "d",
                        "fields": {"project": "android"},
                    },
                }
            ],
        },
    )
    assert ws.list_items("projects") == []
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": "z",
            "title": "Z",
            "description": "d",
            "fields": {"project": "android"},
        },
    )
    assert [i.id for i in ws.list_items("projects")] == ["android"]  # a real write still registers
