from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import ACCOUNTS, LINKS

from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Tools test")
    workspace.create_collection(ACCOUNTS)
    workspace.create_collection(LINKS)
    install_tracker(workspace)
    return workspace


@pytest.fixture
def box(ws: Workspace) -> Toolbox:
    return Toolbox(ws, client="test")


def add(box: Toolbox, item_id: str = "staging-admin", **extra: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "collection": "test-accounts",
        "id": item_id,
        "title": "Staging admin",
        "description": "Admin of the staging workspace.",
        "fields": {"email": "qa@example.com"},
    }
    args.update(extra)
    result: dict[str, Any] = box.call("add_item", args)
    return result


def test_get_context_describes_the_workspace(box: Toolbox) -> None:
    add(box)
    context = box.call("get_context")
    assert context["workspace"] == "Tools test"
    counts = {c["id"]: c["items"] for c in context["collections"]}
    assert counts["test-accounts"] == 1
    assert counts["todos"] == 0
    assert {w["id"] for w in context["workflows"]} == {"todo", "rca", "release"}
    assert all("schema_version" not in c for c in context["collections"])


def test_add_get_list_and_search(box: Toolbox) -> None:
    created = add(box, tags=["staging"])
    assert created["id"] == "staging-admin"
    assert box.call("get_item", {"collection": "test-accounts", "id": "staging-admin"})["tags"] == [
        "staging"
    ]
    listed = box.call("list_items", {"collection": "test-accounts"})
    assert (listed["total"], listed["truncated"]) == (1, False)
    assert box.call("search", {"query": "staging"})["hits"][0]["id"] == "staging-admin"


def test_list_items_filters_and_limits(box: Toolbox) -> None:
    for n in range(5):
        add(box, f"item-{n}", **({"parent": "item-0"} if n else {}))
    assert box.call("list_items", {"collection": "test-accounts", "roots_only": True})["total"] == 1
    assert box.call("list_items", {"collection": "test-accounts", "parent": "item-0"})["total"] == 4
    limited = box.call("list_items", {"collection": "test-accounts", "limit": 2})
    assert (len(limited["items"]), limited["truncated"]) == (2, True)


def test_secret_fields_are_masked_and_never_resolved(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAGING_ADMIN_PASSWORD", "swordfish-value-9")
    box = Toolbox(box.workspace, client="test")  # sees the variable
    add(
        box,
        fields={
            "email": "qa@example.com",
            "password": {"secret_ref": "env:STAGING_ADMIN_PASSWORD"},
        },
    )
    shown = box.call("get_item", {"collection": "test-accounts", "id": "staging-admin"})
    assert shown["fields"]["password"] == "••••"
    everything = json.dumps(
        [shown, box.call("search", {"query": "staging"}), box.call("get_context")]
    )
    assert "swordfish-value-9" not in everything
    assert "STAGING_ADMIN_PASSWORD" not in everything


def test_a_secret_value_that_leaks_into_text_is_scrubbed(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAGING_ADMIN_PASSWORD", "swordfish-value-9")
    box = Toolbox(ws, client="test")
    add(
        box,
        fields={"email": "a@example.com", "password": {"secret_ref": "env:STAGING_ADMIN_PASSWORD"}},
    )
    # someone pastes the value into a description, and an agent asks for an item named like the value
    box.call(
        "update_item",
        {
            "collection": "test-accounts",
            "id": "staging-admin",
            "description": "the password is swordfish-value-9",
        },
    )
    shown = box.call("get_item", {"collection": "test-accounts", "id": "staging-admin"})
    assert "swordfish-value-9" not in json.dumps(shown)
    with pytest.raises(ToolError) as caught:
        box.call("get_item", {"collection": "test-accounts", "id": "swordfish-value-9"})
    assert "swordfish-value-9" not in str(caught.value)


def test_token_shaped_text_is_scrubbed(box: Toolbox) -> None:
    token = (
        "zapikey=" + "abcdef0123456789"
    )  # built in two parts so the secret scan has nothing to flag
    add(box, description=f"webhook {token} here")
    shown = box.call("get_item", {"collection": "test-accounts", "id": "staging-admin"})
    assert "abcdef0123456789" not in json.dumps(shown)


def test_update_merges_fields_and_clears_a_parent(box: Toolbox) -> None:
    add(box, "parent-item")
    add(box, "child", parent="parent-item", fields={"email": "a@example.com", "data_center": "in"})
    updated = box.call(
        "update_item",
        {
            "collection": "test-accounts",
            "id": "child",
            "fields": {"data_center": "jp"},
            "parent": None,
        },
    )
    assert updated["fields"] == {"email": "a@example.com", "data_center": "jp"}
    assert "parent" not in updated


def test_state_changes_only_with_move_item(box: Toolbox) -> None:
    box.call(
        "add_item",
        {"collection": "todos", "id": "fix-it", "title": "Fix it", "description": "Fix."},
    )
    assert box.call("get_item", {"collection": "todos", "id": "fix-it"})["state"] == "open"
    with pytest.raises(ToolError):  # state is not an argument of update_item
        box.call("update_item", {"collection": "todos", "id": "fix-it", "state": "done"})
    moved = box.call(
        "move_item", {"collection": "todos", "id": "fix-it", "to_state": "in-progress"}
    )
    assert moved["state"] == "in-progress"
    with pytest.raises(ToolError) as caught:
        box.call("move_item", {"collection": "todos", "id": "fix-it", "to_state": "done"})
    assert "does not allow" in str(caught.value)
    assert box.call("list_items", {"collection": "todos", "state": "in-progress"})["total"] == 1


def test_add_collection_creates_a_category(box: Toolbox) -> None:
    created = box.call(
        "add_collection",
        {
            "id": "api-refs",
            "title": "API references",
            "description": "Links to API docs.",
            "fields": [{"name": "version", "type": "text"}],
        },
    )
    assert created["items"] == 0
    assert "api-refs" in {c["id"] for c in box.call("list_collections")["collections"]}


def test_add_workflow_gives_a_collection_its_own_states(box: Toolbox) -> None:
    box.call(
        "add_workflow",
        {
            "id": "ideas",
            "title": "Ideas",
            "description": "Ideas from new to decided.",
            "states": [
                {"id": "new", "title": "New", "initial": True},
                {"id": "exploring", "title": "Exploring"},
                {"id": "dropped", "title": "Dropped", "final": True},
            ],
            "moves": [{"from": "new", "to": "exploring"}, {"from": "*", "to": "dropped"}],
        },
    )
    box.call(
        "add_collection",
        {"id": "idea-box", "title": "Idea box", "description": "Ideas.", "workflow": "ideas"},
    )
    box.call("add_item", {"collection": "idea-box", "id": "a", "title": "A", "description": "d"})
    assert (
        box.call("move_item", {"collection": "idea-box", "id": "a", "to_state": "exploring"})[
            "state"
        ]
        == "exploring"
    )


def test_add_workflow_refuses_a_broken_or_repeated_workflow(box: Toolbox) -> None:
    broken = {
        "id": "bad",
        "title": "Bad",
        "description": "No initial state.",
        "states": [{"id": "a", "title": "A"}],
    }
    with pytest.raises(ToolError):
        box.call("add_workflow", broken)
    assert "bad" not in {w["id"] for w in box.call("list_workflows")["workflows"]}
    with pytest.raises(ToolError):
        box.call(
            "add_workflow",
            {**broken, "id": "todo", "states": [{"id": "a", "title": "A", "initial": True}]},
        )


def test_read_only_toolbox_offers_and_runs_only_read_tools(ws: Workspace) -> None:
    box = Toolbox(ws, read_only=True)
    assert {t.tier for t in box.tools()} == {"read"}
    with pytest.raises(ToolError) as caught:
        box.call("add_item", {"collection": "todos", "id": "x", "title": "x", "description": "x"})
    assert "read-only" in str(caught.value)
    assert box.call("get_context")["workspace"] == "Tools test"


def test_unknown_tool_and_bad_arguments_give_value_free_errors(box: Toolbox) -> None:
    with pytest.raises(ToolError):
        box.call("delete_item", {"collection": "todos", "id": "x"})
    with pytest.raises(ToolError) as caught:
        box.call("get_item", {"collection": "Not Valid", "id": "x"})
    assert "Not Valid" not in str(caught.value)
    with pytest.raises(ToolError):
        box.call("search", {"query": "x", "limit": 500})


def test_write_calls_are_audited_without_values(box: Toolbox, ws: Workspace) -> None:
    add(box, description="a long private description")
    with pytest.raises(ToolError):
        add(box)  # duplicate id
    box.call("search", {"query": "staging"})  # reads are not recorded
    lines = (ws.root / "local" / "audit.jsonl").read_text().splitlines()
    entries = [json.loads(line) for line in lines]
    assert [(e["tool"], e["ok"], e["collection"], e["item"], e["client"]) for e in entries] == [
        ("add_item", True, "test-accounts", "staging-admin", "test"),
        ("add_item", False, "test-accounts", "staging-admin", "test"),
    ]
    assert "private description" not in "".join(lines)


def test_an_unexpected_failure_does_not_leak_its_details(box: Toolbox) -> None:
    def broken(_: dict[str, Any]) -> Any:
        raise RuntimeError("internal detail that must not be shown")

    box._handlers["get_context"] = broken
    with pytest.raises(ToolError) as caught:
        box.call("get_context")
    assert "internal detail" not in str(caught.value)
    assert "RuntimeError" in str(caught.value)


def test_a_collection_can_be_named_by_its_title(box: Toolbox) -> None:
    by_id = box.call("list_items", {"collection": "todos"})
    assert box.call("list_items", {"collection": "Todos"}) == by_id
    assert box.call("list_items", {"collection": "Root cause analyses"})["total"] == 0
    box.call("add_item", {"collection": "TODOS", "id": "a", "title": "A", "description": "A todo."})
    assert box.call("get_item", {"collection": "todos", "id": "a"})["collection"] == "todos"


def test_an_unknown_collection_lists_the_valid_ones(box: Toolbox) -> None:
    with pytest.raises(ToolError) as caught:
        box.call("list_items", {"collection": "backlog"})
    message = str(caught.value)
    assert "collection backlog does not exist" in message and "known collections:" in message
    assert "todos" in message and "rcas" in message


def test_a_refused_move_names_the_states_that_are_allowed(box: Toolbox) -> None:
    box.call("add_item", {"collection": "todos", "id": "x", "title": "X", "description": "A todo."})
    flow = box.workspace.get_workflow("todo")
    allowed = flow.next_states("open")
    assert allowed and "done" not in allowed
    with pytest.raises(ToolError) as caught:
        box.call("move_item", {"collection": "todos", "id": "x", "to_state": "done"})
    assert f"from open you can move to: {', '.join(allowed)}" in str(caught.value)


def test_list_items_filters_by_several_or_negated_states_and_counts_each_state(
    box: Toolbox,
) -> None:
    for name in ("a", "b", "c"):
        box.call(
            "add_item", {"collection": "todos", "id": name, "title": name, "description": "A todo."}
        )
    box.call("move_item", {"collection": "todos", "id": "b", "to_state": "in-progress"})
    box.call("move_item", {"collection": "todos", "id": "c", "to_state": "in-progress"})

    def ids(state: str) -> list[str]:
        listed = box.call("list_items", {"collection": "todos", "state": state})
        return [i["id"] for i in listed["items"]]

    assert ids("open") == ["a"] and ids("open,in-progress") == ["a", "b", "c"]
    assert ids("!open") == ["b", "c"] and ids("!open,in-progress") == []
    listed = box.call("list_items", {"collection": "todos", "state": "open", "limit": 1})
    assert listed["by_state"] == {"open": 1, "in-progress": 2}  # ignores the state filter
    assert box.call("list_items", {"collection": "test-accounts"}).get("by_state") is None


def test_list_items_and_search_can_return_only_the_fields_asked_for(box: Toolbox) -> None:
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": "a",
            "title": "Alpha",
            "description": "A todo.",
            "fields": {"priority": "high"},
        },
    )
    full = box.call("list_items", {"collection": "todos", "fields": ["*"]})["items"][0]
    slim = box.call("list_items", {"collection": "todos", "fields": ["title", "priority"]})[
        "items"
    ][0]
    assert "description" in full and "state" in full
    assert slim == {
        "id": "a",
        "collection": "todos",
        "title": "Alpha",
        "priority": "high",
    }
    hit = box.call("search", {"query": "alpha", "fields": ["title"]})["hits"][0]
    assert hit == {"id": "a", "collection": "todos", "title": "Alpha"}
    with pytest.raises(ToolError):
        box.call("list_items", {"collection": "todos", "fields": ["not valid!"]})


def test_move_item_through_walks_to_a_later_state(box: Toolbox) -> None:
    box.call("add_item", {"collection": "todos", "id": "x", "title": "X", "description": "A todo."})
    with pytest.raises(ToolError) as caught:
        box.call("move_item", {"collection": "todos", "id": "x", "to_state": "testing"})
    assert "you can move to: in-progress" in str(caught.value)
    moved = box.call(
        "move_item", {"collection": "todos", "id": "x", "to_state": "testing", "through": True}
    )
    assert moved["state"] == "testing"
