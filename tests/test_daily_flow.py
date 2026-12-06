"""Acceptance for alpha 3: the example actions in `examples/actions/` reproduce a working day with nothing but actions,
listeners and `confirm`: a daily focus with carry-over, a stacking guard, and confirming work as live."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from keel import actions
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "actions"


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    ws = Workspace.init(tmp_path / ".keel", "Acceptance")
    install_tracker(ws)
    for example in ("daily", "stacking-guard"):
        shutil.copytree(EXAMPLES / example, ws.root / "actions" / example)
        actions.approve(ws.root, example, by="acceptance")
    return Toolbox(ws, client="mcp")


def add(box: Toolbox, todo: str, priority: str | None = None, project: str = "web") -> None:
    fields = {"project": project, **({"priority": priority} if priority else {})}
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": todo,
            "title": todo.title(),
            "description": "d",
            "fields": fields,
        },
    )


def daily(box: Toolbox, date: str) -> dict[str, object]:
    out = box.call("run_action", {"id": "daily", "args": {"date": date}})
    assert out["ok"], out
    return dict(out["output"])


def test_the_examples_pass_their_own_checks(box: Toolbox) -> None:
    for example in ("daily", "stacking-guard"):
        report = actions.check(box.workspace.root, example)
        assert report.ok, [line.text for line in report.lines if not line.ok]
        assert any("passed" in line.text for line in report.lines)


def test_checking_does_not_change_the_daily_record(box: Toolbox) -> None:
    actions.check(box.workspace.root, "daily")
    assert not (box.workspace.root / "local" / "daily-state.json").exists()


def test_an_empty_day_suggests_the_urgent_open_todos_in_order(box: Toolbox) -> None:
    add(box, "later", "low")
    add(box, "p1-thing", "P1")
    add(box, "p0-thing", "P0")
    result = daily(box, "2026-03-02")
    assert result["focus"] == [] and result["suggested"] == ["p0-thing", "p1-thing"]
    assert "nothing is in progress" in str(result["text"])


def test_carry_over_counts_days_and_flags_at_five(box: Toolbox) -> None:
    add(box, "big-refactor", "P1")
    box.call("move_item", {"collection": "todos", "id": "big-refactor", "to_state": "in-progress"})
    texts = [str(daily(box, f"2026-03-0{day}")["text"]) for day in range(2, 8)]  # six days
    assert "[x" not in texts[0]  # first day: not carried yet
    assert "[x1]" in texts[1] and "[x4]" in texts[4]
    assert "stuck" not in texts[4]
    assert "[x5]" in texts[5] and "stuck" in texts[5]


def test_running_twice_on_one_day_changes_nothing(box: Toolbox) -> None:
    add(box, "steady")
    box.call("move_item", {"collection": "todos", "id": "steady", "to_state": "in-progress"})
    daily(box, "2026-03-02")
    first = daily(box, "2026-03-03")
    again = daily(box, "2026-03-03")
    assert first["text"] == again["text"] and "[x1]" in str(again["text"])


def test_finished_work_leaves_the_focus_and_its_counter(box: Toolbox) -> None:
    add(box, "short")
    box.call("move_item", {"collection": "todos", "id": "short", "to_state": "in-progress"})
    daily(box, "2026-03-02")
    box.call("move_item", {"collection": "todos", "id": "short", "to_state": "testing"})
    assert daily(box, "2026-03-03")["focus"] == []
    box.call("move_item", {"collection": "todos", "id": "short", "to_state": "in-progress"})
    assert "[x" not in str(daily(box, "2026-03-04")["text"])  # it starts again from nothing


def test_the_stacking_guard_warns_through_a_real_move(box: Toolbox) -> None:
    for todo in ("one", "two", "three"):
        add(box, todo)
    for todo in ("one", "two"):
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "in-progress"})
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "testing"})
    result = box.call(
        "move_item", {"collection": "todos", "id": "three", "to_state": "in-progress"}
    )
    assert "already wait in testing" in str(result["actions"])
    assert (
        box.workspace.get_item("todos", "three").state == "in-progress"
    )  # advising does not stop it


def test_switched_to_block_the_guard_stops_the_move(box: Toolbox) -> None:
    manifest = box.workspace.root / "actions" / "stacking-guard" / "action.md"
    manifest.write_text(
        manifest.read_text().replace("mode: advise", "mode: block"), encoding="utf-8"
    )
    assert (
        actions.get(box.workspace.root, "stacking-guard").status == "changed"
    )  # a changed file is off until approved
    actions.approve(box.workspace.root, "stacking-guard", by="acceptance")
    for todo in ("one", "two", "three"):
        add(box, todo)
    for todo in ("one", "two"):
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "in-progress"})
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "testing"})
    with pytest.raises(ToolError) as caught:
        box.call("move_item", {"collection": "todos", "id": "three", "to_state": "in-progress"})
    assert caught.value.code == "blocked_by_action"


def test_confirm_closes_the_loop_and_the_guard_goes_quiet(box: Toolbox) -> None:
    for todo in ("one", "two", "three"):
        add(box, todo)
    for todo in ("one", "two"):
        box.call(
            "add_item",
            {
                "collection": "changelog",
                "id": f"log-{todo}",
                "title": f"{todo} shipped",
                "description": "d",
                "fields": {"todo": todo, "project": "web", "status": "testing"},
            },
        )
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "in-progress"})
        box.call("move_item", {"collection": "todos", "id": todo, "to_state": "testing"})
    assert box.call("confirm", {})["applied"] is False
    assert box.call("confirm", {"all": True})["applied"] is True
    result = box.call(
        "move_item", {"collection": "todos", "id": "three", "to_state": "in-progress"}
    )
    assert "already wait" not in str(result.get("actions", ""))
