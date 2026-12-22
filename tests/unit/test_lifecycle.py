from __future__ import annotations

import datetime
import subprocess
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.briefing import briefing
from keel.briefing_text import render
from keel.model import Collection
from keel.presets import install_command_center, install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

T0 = datetime.datetime(2026, 12, 4, 10, 0, tzinfo=datetime.UTC)


def toolbox(ws: Workspace, client: str = "alice") -> Toolbox:
    box = Toolbox(ws, client=client)
    box.clock = lambda: T0
    return box


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Lifecycle")
    install_tracker(workspace)
    workspace.add_item(
        make_item("x", collection="todos", title="Fix login", fields={"project": "app"})
    )
    return workspace


def args(**extra: object) -> dict[str, object]:
    return {"collection": "todos", "id": "x"} | extra


def test_start_claims_moves_to_the_first_working_state_and_suggests_a_branch(ws: Workspace) -> None:
    result = toolbox(ws).call("start_item", args())
    assert result["state"] == "in-progress" and result["fields"]["claimed_by"] == "alice"
    assert (
        result["suggested_branch"] == "keel/todos-x"
        and result["fields"]["branch"] == "keel/todos-x"
    )
    again = toolbox(ws).call(
        "start_item", args()
    )  # resuming is not an error and changes nothing important
    assert again["state"] == "in-progress" and again["fields"]["branch"] == "keel/todos-x"


def test_start_can_name_the_branch_and_the_state_and_respects_another_holders_claim(
    ws: Workspace,
) -> None:
    result = toolbox(ws).call("start_item", args(branch="fix/login", to_state="in-progress"))
    assert result["fields"]["branch"] == "fix/login"
    with pytest.raises(ToolError) as caught:
        toolbox(ws, "bob").call("start_item", args())
    assert "claimed by alice" in str(caught.value)
    with pytest.raises(ToolError) as refused:
        toolbox(ws, "alice").call("start_item", args(to_state="done"))  # a start is not a finish
    assert (
        "working state" in str(refused.value) and ws.get_item("todos", "x").state == "in-progress"
    )


def test_a_note_is_dated_signed_appended_and_never_blocked_by_a_claim(ws: Workspace) -> None:
    toolbox(ws).call("start_item", args())
    toolbox(ws).call("add_note", args(text="Reproduced; the bug is in the validator."))
    result = toolbox(ws, "bob").call(
        "add_note", args(text="Next: add a test for the empty password.")
    )
    lines = result["fields"]["notes"].splitlines()
    assert lines == [
        "2026-12-04 alice: Reproduced; the bug is in the validator.",
        "2026-12-04 bob: Next: add a test for the empty password.",
    ]
    with pytest.raises(ToolError):
        toolbox(ws).call("add_note", args(text="   "))


def test_a_long_note_is_kept_whole_and_a_longer_one_is_refused(ws: Workspace) -> None:
    box = toolbox(ws)
    box.call("add_note", args(text="hand-off: " + "x" * 1500 + " end."))
    item = ws.get_item("todos", str(args()["id"]))
    assert str(item.fields["notes"]).endswith(" end.")
    with pytest.raises(Exception, match="maxLength|shorten"):
        box.call("add_note", args(text="y" * 2001))


def test_old_notes_fall_off_so_the_field_stays_small(ws: Workspace) -> None:
    box = toolbox(ws)
    for n in range(60):
        box.call("add_note", args(text=f"note number {n} " + "x" * 90))
    notes = ws.get_item("todos", "x").fields["notes"]
    assert isinstance(notes, str) and len(notes) <= 4000 and "note number 59" in notes
    assert "note number 0 " not in notes


def test_the_latest_note_shows_in_the_briefing_for_in_flight_work(ws: Workspace) -> None:
    box = toolbox(ws)
    box.call("start_item", args())
    box.call("add_note", args(text="Waiting for the staging deploy."))
    text = "\n".join(render(briefing(ws, None, now=T0)))
    assert "x: Fix login (claimed by alice)" in text and "Waiting for the staging deploy." in text


def test_finish_walks_to_the_end_writes_the_changelog_row_and_releases_the_claim(
    ws: Workspace,
) -> None:
    box = toolbox(ws)
    box.call("start_item", args())
    result = box.call("finish_item", args(note="Fixed in the validator."))
    assert result["state"] == "done" and "claimed_by" not in result["fields"]
    row = ws.get_item("changelog", "todos-x")
    assert row.title == "Fix login" and row.fields["todo"] == "x" and row.fields["project"] == "app"
    assert "Fixed in the validator." in row.description
    assert "2026-12-04 alice: Fixed in the validator." in result["fields"]["notes"]
    again = box.call("finish_item", args())  # repeatable
    assert again["state"] == "done" and len(ws.list_items("changelog")) == 1


def test_finish_creates_the_changelog_row_before_a_rule_that_needs_it(tmp_path: Path) -> None:
    gated = Workspace.init(tmp_path / "gated", "Gated")
    install_tracker(gated, definition_of_done=True)  # in-progress -> testing needs a changelog row
    gated.add_item(make_item("x", collection="todos", title="Fix login", fields={}))
    assert toolbox(gated).call("finish_item", args())["state"] == "done"


def test_finish_that_fails_undoes_the_row_it_wrote_and_changes_nothing(tmp_path: Path) -> None:
    from keel.workflow import Move, Rule, State, Workflow

    flow = Workflow(
        "strict",
        "Strict",
        "needs an approval.",
        (State("open", "Open", initial=True), State("done", "Done", final=True)),
        (Move("open", "done", (Rule("require_field", "approved", message="needs approval"),)),),
    )
    ws = Workspace.init(tmp_path / "s", "S")
    install_tracker(ws)
    ws.create_workflow(flow)
    ws.create_collection(
        Collection(
            "jobs", "Jobs", "J.", workflow="strict", fields=ws.get_collection("todos").fields
        )
    )
    ws.add_item(make_item("j", collection="jobs", title="J", fields={}))
    with pytest.raises(ToolError) as caught:
        toolbox(ws).call("finish_item", {"collection": "jobs", "id": "j"})
    assert "needs approval" in str(caught.value)
    assert ws.get_item("jobs", "j").state == "open" and ws.list_items("changelog") == []


def test_finish_without_a_changelog_row_when_asked(ws: Workspace) -> None:
    toolbox(ws).call("finish_item", args(changelog=False))
    assert ws.list_items("changelog") == []


def test_finish_records_the_commit_of_the_project_when_it_is_a_git_repository(
    ws: Workspace,
) -> None:
    def git(*a: str) -> None:
        subprocess.run(
            ["git", "-C", str(ws.root), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    (ws.root / "f.txt").write_text("x")
    git("add", "f.txt")
    git("commit", "-q", "-m", "c")
    sha = subprocess.run(
        ["git", "-C", str(ws.root), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    result = toolbox(ws).call("finish_item", args())
    assert f"at commit {sha}" in result["fields"]["notes"]
    assert f"commit {sha}" in ws.get_item("changelog", "todos-x").description


def test_the_command_center_links_the_row_through_entry_and_finishes_at_completed(
    tmp_path: Path,
) -> None:
    center = Workspace.init(tmp_path / "cc", "CC")
    install_command_center(center)
    center.add_item(make_item("w", collection="now", title="Ship it", fields={"project": "app"}))
    box = toolbox(center)
    started = box.call("start_item", {"collection": "now", "id": "w", "to_state": "implementation"})
    assert started["state"] == "implementation"
    done = box.call("finish_item", {"collection": "now", "id": "w"})
    assert done["state"] == "completed"
    assert center.get_item("changelog", "now-w").fields["entry"] == "w"


def test_a_collection_without_the_work_fields_gets_them_when_work_starts(ws: Workspace) -> None:
    ws.create_collection(Collection("plain", "Plain", "P.", workflow="todo"))
    ws.add_item(make_item("p", collection="plain", title="P", fields={}))
    result = toolbox(ws).call("start_item", {"collection": "plain", "id": "p"})
    assert result["state"] == "in-progress" and result["fields"]["claimed_by"] == "alice"


def test_start_note_and_done_from_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from keel.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KEEL_ACTOR", "alice")
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["add", "todos", "x", "--title", "Fix login", "--description", "d"]) == 0
    capsys.readouterr()
    assert main(["start", "todos", "x"]) == 0
    out = capsys.readouterr().out
    assert "[in-progress]" in out and "suggested branch: keel/todos-x" in out
    assert main(["note", "todos", "x", "tried", "the", "validator"]) == 0
    assert "alice: tried the validator" in capsys.readouterr().out
    assert main(["briefing", "--all"]) == 0
    assert "last note: " in capsys.readouterr().out
    assert main(["done", "todos", "x", "--note", "fixed it"]) == 0
    assert "[done]" in capsys.readouterr().out
    assert main(["list", "changelog", "--fields", "id", "--format", "compact"]) == 0
    assert capsys.readouterr().out.strip() == "todos-x"


def test_a_note_on_a_collection_without_a_notes_field_adds_the_field(ws: Workspace) -> None:
    ws.add_item(make_item("row", collection="changelog", title="Shipped", fields={}))
    assert "notes" not in {f.name for f in ws.get_collection("changelog").fields}
    result = toolbox(ws).call(
        "add_note", {"collection": "changelog", "id": "row", "text": "checked on staging"}
    )
    assert "checked on staging" in str(result["fields"]["notes"])
    assert "notes" in {
        f.name for f in ws.get_collection("changelog").fields
    }  # added, never removed


def test_a_field_that_is_not_a_work_field_is_not_invented(ws: Workspace) -> None:
    from keel.work import require_fields

    with pytest.raises(Exception) as caught:
        require_fields(ws, ws.get_collection("changelog"), "mood")
    assert "mood" in str(caught.value) and "keel upgrade" not in str(caught.value)
