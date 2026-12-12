from __future__ import annotations

import datetime
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Codes")
    install_tracker(workspace, definition_of_done=True)
    workspace.add_item(make_item("a", collection="todos", title="A", fields={}))
    return workspace


def refused(box: Toolbox, name: str, args: dict[str, object]) -> ToolError:
    with pytest.raises(ToolError) as caught:
        box.call(name, args)
    return caught.value


def test_every_error_has_a_code_and_the_base_codes_are_stable() -> None:
    assert (NotFoundError("x").code, ConflictError("x").code, ValidationError("x").code) == (
        "not_found",
        "conflict",
        "invalid",
    )
    assert ConflictError("x", code="custom", detail={"k": 1}).detail == {"k": 1}


def test_a_refused_move_says_what_is_allowed_as_data(ws: Workspace) -> None:
    box = Toolbox(ws, client="cli")
    error = refused(box, "move_item", {"collection": "todos", "id": "a", "to_state": "testing"})
    assert error.code == "move_not_allowed"
    assert error.detail == {"from": "open", "to": "testing", "allowed": ["in-progress", "dropped"]}
    error = refused(box, "move_item", {"collection": "todos", "id": "a", "to_state": "nope"})
    assert error.code == "unknown_state" and "in-progress" in error.detail["valid"]


def test_a_failed_rule_lists_what_is_unmet(ws: Workspace) -> None:
    box = Toolbox(ws, client="cli")
    box.call("move_item", {"collection": "todos", "id": "a", "to_state": "in-progress"})
    error = refused(box, "move_item", {"collection": "todos", "id": "a", "to_state": "testing"})
    assert error.code == "rule_failed" and error.detail["to"] == "testing"
    assert error.detail["unmet"] and all(isinstance(m, str) for m in error.detail["unmet"])


def test_a_claim_names_the_holder_and_the_expiry(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_ACTOR", "alice")
    Toolbox(ws, client="cli").call("claim_item", {"collection": "todos", "id": "a"})
    monkeypatch.setenv("KEEL_ACTOR", "bob")
    error = refused(
        Toolbox(ws, client="cli"), "update_item", {"collection": "todos", "id": "a", "title": "x"}
    )
    assert error.code == "claimed" and error.detail["claimed_by"] == "alice"
    assert datetime.datetime.fromisoformat(error.detail["until"]).year >= 2026


def test_an_unknown_collection_lists_the_valid_ones(ws: Workspace) -> None:
    error = refused(Toolbox(ws, client="cli"), "list_items", {"collection": "nope"})
    assert error.code == "unknown_collection" and "todos" in error.detail["valid"]


def test_tool_level_errors_have_codes_too(ws: Workspace) -> None:
    box = Toolbox(ws, read_only=True, client="cli")
    assert refused(box, "add_item", {}).code == "read_only"
    assert refused(box, "no_such_tool", {}).code == "unknown_tool"
    assert (
        refused(Toolbox(ws, client="cli"), "get_item", {"collection": "todos", "id": "zzz"}).code
        == "not_found"
    )
    assert refused(Toolbox(ws, client="cli"), "get_item", {"collection": "todos"}).code == "invalid"


def test_the_code_survives_the_scrubber_and_holds_no_values(ws: Workspace) -> None:
    error = refused(
        Toolbox(ws, client="cli"),
        "move_item",
        {"collection": "todos", "id": "a", "to_state": "testing"},
    )
    assert "Codes" not in str(error.detail) and set(error.detail) == {"from", "to", "allowed"}
