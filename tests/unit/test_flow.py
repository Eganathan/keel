"""The command-center preset (now, backlog, changelog with statuses) and the overflow of finished work."""

from __future__ import annotations

import datetime
from dataclasses import replace
from pathlib import Path

import pytest

from keel.doctor import diagnose
from keel.errors import ConflictError
from keel.flow import overflow
from keel.model import Item
from keel.presets import install_command_center
from keel.store import Workspace

TODAY = datetime.date(2026, 12, 3)
STAGES = [
    "planning",
    "ready-for-implementation",
    "implementation",
    "testing",
    "on-hold",
    "ready",
    "completed",
    "archived",
]


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Flow")
    install_command_center(workspace)
    return workspace


def entry(item_id: str, **kw: object) -> Item:
    return Item(
        id=item_id,
        collection="now",
        title=kw.pop("title", f"Entry {item_id}"),  # type: ignore[arg-type]
        description=kw.pop("description", "What this work is."),  # type: ignore[arg-type]
        fields=kw.pop("fields", {}),  # type: ignore[arg-type]
        **kw,  # type: ignore[arg-type]
    )


def finished(ws: Workspace, item_id: str, state: str, since: str, **kw: object) -> None:
    ws.add_item(entry(item_id, state=state, state_since=since, **kw), keep_state=True)


def ago(days: int) -> str:
    return (TODAY - datetime.timedelta(days=days)).isoformat()


# -- the preset ---------------------------------------------------------------------------------------------


def test_the_preset_is_healthy_and_has_the_stages_the_user_named(ws: Workspace) -> None:
    assert diagnose(ws.root, {}).findings == []
    workflow = ws.get_workflow("work")
    assert [s.id for s in workflow.states] == STAGES
    assert workflow.initial.id == "planning"
    assert {s.id for s in workflow.states if s.final} == {"completed", "archived"}
    assert {c.id for c in ws.list_collections()} >= {"todos", "now", "changelog", "docs"}


def test_installing_twice_is_safe(ws: Workspace) -> None:
    before = sorted(p.name for p in ws.root.rglob("*.json"))
    install_command_center(ws)
    assert sorted(p.name for p in ws.root.rglob("*.json")) == before


def test_work_moves_forward_back_and_aside(ws: Workspace) -> None:
    ws.add_item(entry("a"))
    path = [
        "ready-for-implementation",
        "implementation",
        "testing",
        "implementation",
        "testing",
        "ready",
        "completed",
    ]
    for stage in path:
        assert ws.move("now", "a", stage).state == stage
    assert ws.move("now", "a", "implementation").state == "implementation"  # reopened
    assert ws.move("now", "a", "on-hold").state == "on-hold"
    assert ws.move("now", "a", "implementation").state == "implementation"  # resumed
    assert ws.move("now", "a", "archived").state == "archived"


def test_stages_cannot_be_skipped(ws: Workspace) -> None:
    ws.add_item(entry("a"))
    for target in ("implementation", "testing", "ready", "completed"):
        with pytest.raises(ConflictError):
            ws.move("now", "a", target)


def test_the_changelog_has_the_status_flow_and_fields_of_a_row(ws: Workspace) -> None:
    workflow = ws.get_workflow("changelog")
    assert [s.id for s in workflow.states][:6] == ["dev", "testing", "mr", "qa", "ready", "live"]
    names = {f.name for f in ws.get_collection("changelog").fields}
    assert {"date", "type", "project", "version", "entry"} <= names


def test_definition_of_done_needs_a_changelog_row_before_testing(tmp_path: Path) -> None:
    strict = Workspace.init(tmp_path / "strict", "Strict")
    install_command_center(strict, definition_of_done=True)
    strict.add_item(entry("a"))
    for stage in ("ready-for-implementation", "implementation"):
        strict.move("now", "a", stage)
    with pytest.raises(ConflictError, match="changelog"):
        strict.move("now", "a", "testing")
    strict.add_item(
        Item("row", "changelog", "Did a", "A change.", fields={"entry": "a"}),
    )
    assert strict.move("now", "a", "testing").state == "testing"


# -- overflow -----------------------------------------------------------------------------------------------


def test_finished_work_older_than_the_limit_becomes_a_changelog_row(ws: Workspace) -> None:
    finished(
        ws,
        "old-done",
        "completed",
        ago(120),
        title="Fix the login page",
        description="Why and how it was fixed.",
        fields={"project": "android", "kind": "fix", "release": "4.3.8"},
    )
    report = overflow(ws, today=TODAY)
    assert report.moved == []  # a dry run changes nothing
    assert report.would_move == ["old-done"]
    assert ws.get_item("now", "old-done")

    report = overflow(ws, apply=True, today=TODAY)
    assert report.moved == ["old-done"] and report.rows_created == ["old-done"]
    with pytest.raises(Exception, match="does not exist"):
        ws.get_item("now", "old-done")
    row = ws.get_item("changelog", "old-done")
    assert (row.state, row.title, row.description) == (
        "live",
        "Fix the login page",
        "Why and how it was fixed.",
    )
    assert row.fields == {
        "date": ago(120),
        "type": "fix",
        "project": "android",
        "version": "4.3.8",
        "entry": "old-done",
    }
    assert overflow(ws, apply=True, today=TODAY).moved == []  # a second run finds nothing


def test_archived_work_overflows_as_archived_not_as_shipped(ws: Workspace) -> None:
    finished(ws, "dropped", "archived", ago(100))
    overflow(ws, apply=True, today=TODAY)
    assert ws.get_item("changelog", "dropped").state == "archived"


def test_only_finished_and_old_entries_move(ws: Workspace) -> None:
    finished(ws, "fresh-done", "completed", ago(10))
    finished(ws, "just-inside", "completed", ago(90))  # exactly the limit stays
    finished(ws, "old-hold", "on-hold", ago(400))
    finished(ws, "old-plan", "planning", ago(400))
    finished(ws, "old-impl", "implementation", ago(400))
    finished(ws, "old-done", "completed", ago(91))
    report = overflow(ws, apply=True, today=TODAY)
    assert report.moved == ["old-done"]
    assert {i.id for i in ws.list_items("now")} == {
        "fresh-done",
        "just-inside",
        "old-hold",
        "old-plan",
        "old-impl",
    }


def test_the_limit_is_the_workspaces_setting_unless_given(ws: Workspace) -> None:
    finished(ws, "a", "completed", ago(40))
    assert overflow(ws, apply=False, today=TODAY).would_move == []
    ws.set_retention_days(30)
    assert overflow(ws, apply=False, today=TODAY).would_move == ["a"]
    assert overflow(ws, days=60, apply=False, today=TODAY).would_move == []


def test_an_existing_changelog_row_is_kept_not_duplicated(ws: Workspace) -> None:
    finished(ws, "a", "completed", ago(100))
    ws.add_item(
        Item("a-row", "changelog", "Did a", "Already logged.", fields={"entry": "a"}),
    )
    report = overflow(ws, apply=True, today=TODAY)
    assert report.moved == ["a"] and report.rows_created == []
    assert [i.id for i in ws.list_items("changelog")] == ["a-row"]


def test_a_parent_waits_until_every_sub_item_is_also_finished_and_old(ws: Workspace) -> None:
    finished(ws, "parent", "completed", ago(200))
    finished(ws, "child-old", "completed", ago(200), parent="parent")
    finished(ws, "child-open", "implementation", ago(5), parent="parent")
    assert overflow(ws, apply=True, today=TODAY).moved == ["child-old"]
    assert {i.id for i in ws.list_items("now")} == {"parent", "child-open"}


def test_an_id_clash_in_the_changelog_gets_a_new_row_id(ws: Workspace) -> None:
    ws.add_item(Item("a", "changelog", "Unrelated", "Another row.", fields={"entry": "other"}))
    finished(ws, "a", "completed", ago(100))
    report = overflow(ws, apply=True, today=TODAY)
    assert report.rows_created == ["a-log"]
    assert ws.get_item("changelog", "a-log").fields["entry"] == "a"


def test_overflow_leaves_a_healthy_workspace(ws: Workspace) -> None:
    finished(ws, "a", "completed", ago(100), fields={"kind": "feature"})
    finished(ws, "b", "archived", ago(100))
    overflow(ws, apply=True, today=TODAY)
    assert diagnose(ws.root, {}).findings == []
    assert replace(ws.get_item("changelog", "a")).fields["type"] == "feature"


# -- nothing is lost on the way to the changelog ----------------------------------------------------------


def test_the_plan_priority_and_hierarchy_survive_the_overflow(ws: Workspace) -> None:
    finished(ws, "parent", "completed", ago(200), fields={"plan": "memo/a.md", "priority": "P1"})
    finished(ws, "child", "completed", ago(200), parent="parent", fields={"priority": "P0"})
    overflow(ws, apply=True, today=TODAY)
    parent, child = ws.get_item("changelog", "parent"), ws.get_item("changelog", "child")
    assert parent.fields["plan"] == "memo/a.md" and parent.fields["priority"] == "P1"
    assert child.parent == "parent" and child.fields["priority"] == "P0"
    assert diagnose(ws.root, {}).findings == []


# -- the agent's tools ---------------------------------------------------------------------------------------


def test_the_agent_can_see_what_is_due_then_move_it_and_the_audit_says_so(ws: Workspace) -> None:
    from keel.tools import Toolbox

    box = Toolbox(ws, client="claude")
    finished(ws, "old", "completed", ago(200), title="Old work")
    finished(ws, "fresh", "completed", ago(3))
    due = box.call("overflow_due", {})
    assert due["days"] == 90 and [d["id"] for d in due["due"]] == ["old"]
    assert due["due"][0]["title"] == "Old work" and due["due"][0]["state"] == "completed"
    assert ws.get_item("now", "old")  # looking changes nothing

    done = box.call("overflow", {})
    assert done["moved"] == ["old"] and done["rows_created"] == ["old"]
    assert ws.get_item("changelog", "old").state == "live"
    audit = (ws.root / "local" / "audit.jsonl").read_text(encoding="utf-8")
    assert '"tool": "overflow"' in audit and '"client": "claude"' in audit
    assert box.call("overflow_due", {})["due"] == []


def test_a_read_only_agent_can_look_but_not_move_or_change_the_setting(ws: Workspace) -> None:
    from keel.tools import Toolbox, ToolError

    box = Toolbox(ws, read_only=True)
    names = {t.name for t in box.tools()}
    assert "overflow_due" in names and not {"overflow", "set_retention"} & names
    with pytest.raises(ToolError, match="read-only"):
        box.call("overflow", {})


def test_the_agent_can_set_the_retention_and_the_context_shows_it(ws: Workspace) -> None:
    from keel.tools import Toolbox, ToolError

    box = Toolbox(ws)
    assert box.call("set_retention", {"days": 45}) == {"retention_days": 45}
    assert Workspace.open(ws.root).retention_days == 45
    assert box.call("get_context", {})["retention_days"] == 45
    with pytest.raises(ToolError):
        box.call("set_retention", {"days": 0})


def test_the_briefing_tells_the_agent_when_something_is_due(ws: Workspace) -> None:
    from keel.briefing import briefing

    assert "housekeeping" not in briefing(ws)
    finished(ws, "old", "completed", ago(200))
    finished(ws, "old2", "archived", ago(200))
    note = briefing(ws)["housekeeping"]
    assert note["overflow_due"] == 2 and note["retention_days"] == 90
    assert "overflow" in note["next"]
