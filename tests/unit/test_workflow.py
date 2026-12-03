from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.model import Collection, FieldDef, Item
from keel.presets import install_tracker
from keel.store import Workspace
from keel.workflow import Move, Rule, State, Workflow

NEW = State("new", "New", initial=True)
DONE = State("done", "Done", final=True)


def make_workflow(
    states: tuple[State, ...] = (NEW, DONE), moves: tuple[Move, ...] = (Move("new", "done"),)
) -> Workflow:
    return Workflow("flow", "Flow", "Two states.", states, moves)


@pytest.fixture
def tracker(tmp_path: Path) -> Workspace:
    ws = Workspace.init(tmp_path / "ws", "Tracker")
    install_tracker(ws)
    return ws


def todo(item_id: str = "fix-login") -> Item:
    return make_item(item_id, collection="todos", title="Fix login", fields={})


def test_workflow_must_be_consistent(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "W")
    bad_workflows = [
        make_workflow(states=(State("a", "A"), State("b", "B")), moves=()),  # no initial state
        make_workflow(states=(State("a", "A", initial=True), State("b", "B", initial=True))),
        make_workflow(moves=(Move("new", "nowhere"),)),
        make_workflow(moves=(Move("ghost", "done"),)),
        make_workflow(states=(NEW, State("new", "Again")), moves=()),
    ]
    for bad in bad_workflows:
        with pytest.raises(ValidationError):
            ws.create_workflow(bad)


def test_workflow_round_trips_and_duplicates_are_refused(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "W")
    flow = make_workflow(moves=(Move("new", "done", (Rule("require_field", "owner"),)),))
    ws.create_workflow(flow)
    assert ws.get_workflow("flow") == flow
    assert [w.id for w in ws.list_workflows()] == ["flow"]
    with pytest.raises(ConflictError):
        ws.create_workflow(flow)
    with pytest.raises(NotFoundError):
        ws.get_workflow("missing")


def test_a_collection_must_name_an_existing_workflow(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "W")
    with pytest.raises(NotFoundError):
        ws.create_collection(Collection("c", "C", "Needs a flow.", workflow="missing"))


def test_new_items_start_in_the_initial_state(tracker: Workspace) -> None:
    assert tracker.add_item(todo()).state == "open"
    assert tracker.get_item("todos", "fix-login").state == "open"
    with pytest.raises(ConflictError):
        tracker.add_item(replace(todo("other"), state="done"))


def test_a_collection_without_a_workflow_refuses_a_state(workspace: Workspace) -> None:
    with pytest.raises(ValidationError):
        workspace.add_item(replace(make_item(), state="open"))


def test_state_changes_only_through_move(tracker: Workspace) -> None:
    item = tracker.add_item(todo())
    with pytest.raises(ConflictError):
        tracker.update_item(replace(item, state="done"))
    assert tracker.update_item(replace(item, title="New title")).state == "open"


def test_allowed_moves_work_and_others_are_refused(tracker: Workspace) -> None:
    tracker.add_item(todo())
    assert tracker.move("todos", "fix-login", "in-progress").state == "in-progress"
    with pytest.raises(ConflictError):
        tracker.move("todos", "fix-login", "done")  # must pass through testing
    with pytest.raises(ValidationError):
        tracker.move("todos", "fix-login", "nonsense")
    assert tracker.move("todos", "fix-login", "testing").state == "testing"
    assert tracker.move("todos", "fix-login", "done").state == "done"
    assert tracker.move("todos", "fix-login", "open").state == "open"


def test_move_on_a_collection_without_a_workflow_is_refused(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    with pytest.raises(ConflictError):
        workspace.move("test-accounts", "staging-admin", "done")


def test_definition_of_done_rule_needs_a_pointing_changelog_entry(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "DoD")
    install_tracker(ws, definition_of_done=True)
    ws.add_item(todo())
    ws.move("todos", "fix-login", "in-progress")

    with pytest.raises(ConflictError) as caught:
        ws.move("todos", "fix-login", "testing")
    assert "add a changelog entry for this todo first" in str(caught.value)
    assert ws.get_item("todos", "fix-login").state == "in-progress"  # nothing changed

    row = make_item(
        "row-1", collection="changelog", title="Fix login", fields={"todo": "fix-login"}
    )
    ws.add_item(row)
    assert ws.move("todos", "fix-login", "testing").state == "testing"


def test_require_field_rule(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "Fields")
    ws.create_workflow(
        make_workflow(moves=(Move("new", "done", (Rule("require_field", "owner"),)),))
    )
    jobs = Collection("jobs", "Jobs", "Jobs.", workflow="flow", fields=(FieldDef("owner", "text"),))
    ws.create_collection(jobs)
    stored = ws.add_item(make_item("job", collection="jobs", fields={}))
    with pytest.raises(ConflictError) as caught:
        ws.move("jobs", "job", "done")
    assert "owner" in str(caught.value)
    ws.update_item(replace(stored, fields={"owner": "me"}))
    assert ws.move("jobs", "job", "done").state == "done"


def test_any_state_move(tracker: Workspace) -> None:
    tracker.add_item(make_item("v1", collection="releases", title="v1", fields={"version": "1.0"}))
    tracker.move("releases", "v1", "testing")
    tracker.move("releases", "v1", "live")
    assert tracker.move("releases", "v1", "planned").state == "planned"  # the "*" move


def test_install_tracker_is_repeatable(tracker: Workspace) -> None:
    install_tracker(tracker)  # a second run changes nothing and raises nothing
    assert {c.id for c in tracker.list_collections()} == {
        "todos",
        "rcas",
        "releases",
        "changelog",
        "projects",
        "docs",
    }
    assert {w.id for w in tracker.list_workflows()} == {"todo", "rca", "release"}
