"""The agent's side of actions: draft one, list the library, run an approved one. An agent can never approve."""

from __future__ import annotations

from pathlib import Path

import pytest

from keel import actions
from keel.briefing_text import render
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

SCRIPT = 'import json, sys\ndoc = json.load(sys.stdin)\nprint(json.dumps({"text": "hi " + doc["args"].get("who", "you")}))\n'
DRAFT = {
    "id": "greet",
    "title": "Greet",
    "description": "Says hello to someone, for tests.",
    "tier": "read",
    "args": ["who"],
    "script": SCRIPT,
    "instructions": "Run it and show the text.",
}


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    workspace = Workspace.init(tmp_path / ".keel", "Tools")
    install_tracker(workspace)
    return Toolbox(workspace, client="mcp")


def test_drafting_writes_the_two_files_and_never_approves(box: Toolbox) -> None:
    result = box.call("draft_action", DRAFT)
    assert result["status"] == "unapproved" and "keel actions approve greet" in result["next"]
    folder = box.workspace.root / "actions"
    assert (folder / "greet.md").is_file() and (folder / "greet.py").read_text() == SCRIPT
    assert actions.get(box.workspace.root, "greet").action is not None


def test_a_drafted_action_cannot_run_until_a_person_approves(box: Toolbox) -> None:
    box.call("draft_action", DRAFT)
    with pytest.raises(ToolError):
        box.call("run_action", {"id": "greet"})
    actions.approve(box.workspace.root, "greet", by="person")
    result = box.call("run_action", {"id": "greet", "args": {"who": "Keel"}})
    assert result["ok"] is True and result["output"] == {"text": "hi Keel"}


def test_drafting_refuses_to_overwrite_unless_asked_and_then_switches_it_off(box: Toolbox) -> None:
    box.call("draft_action", DRAFT)
    actions.approve(box.workspace.root, "greet", by="person")
    with pytest.raises(ToolError):
        box.call("draft_action", DRAFT)
    changed = box.call("draft_action", {**DRAFT, "script": SCRIPT + "# edit\n", "replace": True})
    assert changed["status"] == "changed"  # the approval no longer covers it


def test_a_bad_draft_writes_nothing(box: Toolbox) -> None:
    for bad in (
        {**DRAFT, "tier": "root"},
        {**DRAFT, "id": "../escape"},
        {**DRAFT, "run": "../evil.py"},
        {**DRAFT, "mode": "block"},  # blocking needs a before_ event
    ):
        with pytest.raises(ToolError):
            box.call("draft_action", bad)
    assert not (box.workspace.root / "actions").exists() or not list(
        (box.workspace.root / "actions").iterdir()
    )


def test_a_script_must_fit_the_size_limit(box: Toolbox) -> None:
    with pytest.raises(ToolError):
        box.call("draft_action", {**DRAFT, "script": "x" * (actions.MAX_BYTES + 1)})


def test_the_library_is_small_and_says_where_each_stands(box: Toolbox) -> None:
    box.call("draft_action", DRAFT)
    [row] = box.call("list_actions", {})["actions"]
    assert row == {
        "id": "greet",
        "title": "Greet",
        "description": "Says hello to someone, for tests.",
        "tier": "read",
        "args": ["who"],
        "status": "unapproved",
        "runs": 0,
        "listens": [],
    }


def test_an_outbound_action_is_refused_while_outbound_is_off(box: Toolbox) -> None:
    box.call("draft_action", {**DRAFT, "id": "notify", "tier": "outbound"})
    actions.approve(box.workspace.root, "notify", by="person")
    with pytest.raises(ToolError) as caught:
        box.call("run_action", {"id": "notify"})
    assert "outbound" in str(caught.value)


def test_the_briefing_lists_runnable_actions_in_a_few_lines(box: Toolbox) -> None:
    for n in range(7):
        box.call("draft_action", {**DRAFT, "id": f"p{n}", "title": f"Action {n}"})
        if n < 6:
            actions.approve(box.workspace.root, f"p{n}", by="person")
    data = box.call("briefing", {})
    library = data["library"]
    assert len(library["shown"]) == 5 and library["more"] == 1 and library["waiting"] == 1
    text = "\n".join(render(data))
    assert "Saved scripts" in text and "p0: Action 0" in text and "waiting for approval" in text


def test_no_library_section_when_there_are_no_actions(box: Toolbox) -> None:
    assert "library" not in box.call("briefing", {})


def test_a_drafted_action_can_carry_its_own_tests(box: Toolbox) -> None:
    cases = [
        {"name": "says hi", "args": {"who": "Keel"}, "expect": {"output": {"text": "hi Keel"}}}
    ]
    box.call("draft_action", {**DRAFT, "tests": cases})
    assert (box.workspace.root / "actions" / "greet.tests.json").is_file()
    plugins_ = actions.get(box.workspace.root, "greet")
    assert plugins_.action is not None and plugins_.action.tests == "greet.tests.json"
    actions.approve(box.workspace.root, "greet", by="person")
    assert actions.check(box.workspace.root, "greet").ok
