"""A todo nobody wants any more is dropped with a reason, not walked to done."""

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
    workspace = Workspace.init(tmp_path / "ws", "Drop")
    install_tracker(workspace)
    workspace.add_item(make_item("old", collection="todos", title="Old idea", fields={}))
    return workspace


def move(ws: Workspace, to: str) -> dict[str, Any]:
    result: dict[str, Any] = Toolbox(ws, client="alice").call(
        "move_item", {"collection": "todos", "id": "old", "to_state": to}
    )
    return result


def test_dropping_needs_a_reason_and_leaves_the_done_list_alone(ws: Workspace) -> None:
    with pytest.raises(ToolError) as caught:
        move(ws, "dropped")
    assert "drop_reason" in str(caught.value)
    Toolbox(ws, client="alice").call(
        "update_item",
        {"collection": "todos", "id": "old", "fields": {"drop_reason": "the feature was retired"}},
    )
    assert move(ws, "dropped")["state"] == "dropped"
    assert [i.id for i in ws.list_items("todos") if i.state == "done"] == []


def test_a_dropped_todo_can_be_reopened_and_any_working_state_can_drop(ws: Workspace) -> None:
    Toolbox(ws, client="alice").call(
        "update_item",
        {"collection": "todos", "id": "old", "fields": {"drop_reason": "not needed"}},
    )
    move(ws, "in-progress")
    assert move(ws, "dropped")["state"] == "dropped"
    assert move(ws, "open")["state"] == "open"
    move(ws, "in-progress")
    move(ws, "testing")
    assert move(ws, "dropped")["state"] == "dropped"


def test_an_older_todo_workflow_gains_dropped_without_losing_anything(tmp_path: Path) -> None:
    from dataclasses import replace

    from keel.presets import ensure_dropped

    workspace = Workspace.init(tmp_path / "old", "Old")
    install_tracker(workspace)
    flow = workspace.get_workflow("todo")
    older = replace(
        flow,
        states=tuple(s for s in flow.states if s.id != "dropped"),
        moves=tuple(m for m in flow.moves if "dropped" not in (m.from_state, m.to)),
    )
    (workspace.root / "workflows" / "todo.json").write_text(
        __import__("json").dumps(older.to_document(), indent=2), encoding="utf-8"
    )
    assert ensure_dropped(workspace) is True
    after = workspace.get_workflow("todo")
    assert {s.id for s in after.states} == {s.id for s in flow.states}
    assert {(m.from_state, m.to) for m in after.moves} == {(m.from_state, m.to) for m in flow.moves}
    assert ensure_dropped(workspace) is False  # nothing left to do


def test_a_workflow_someone_made_their_own_is_left_alone(tmp_path: Path) -> None:
    from keel.presets import ensure_dropped

    workspace = Workspace.init(tmp_path / "own", "Own")
    assert ensure_dropped(workspace) is False  # no todo workflow at all


def test_upgrade_adds_dropped_and_points_at_the_stop_hook(tmp_path: Path) -> None:
    import json
    import subprocess
    import sys

    project = tmp_path / "p"
    workspace = Workspace.init(project / ".keel", "Up")
    install_tracker(workspace)
    flow = workspace.get_workflow("todo")
    older = flow.__class__(
        flow.id,
        flow.title,
        flow.description,
        tuple(s for s in flow.states if s.id != "dropped"),
        tuple(m for m in flow.moves if "dropped" not in (m.from_state, m.to)),
    )
    (workspace.root / "workflows" / "todo.json").write_text(
        json.dumps(older.to_document()), encoding="utf-8"
    )
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {"hooks": [{"type": "command", "command": "keel briefing --hook"}]}
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, "-m", "keel", "upgrade", "--workspace", str(workspace.root)],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    assert "todos can now be dropped" in done.stdout, done.stdout + done.stderr
    assert "keel init-agent --write hooks" in done.stdout
