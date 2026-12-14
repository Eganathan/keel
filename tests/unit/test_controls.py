"""Switching actions off and on, and running them without an agent: arguments, hints and choices."""

from __future__ import annotations

from pathlib import Path

import pytest

from keel import actions, modes
from keel.errors import ConflictError, ValidationError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

SCRIPT = """import json, os, sys
doc = json.load(sys.stdin)
print(json.dumps({"args": doc["args"], "env": os.environ.get("KEEL_ARG_SITE")}))
"""
DRAFT = {
    "id": "preview",
    "title": "Preview",
    "description": "Shows which site it was given, for tests.",
    "tier": "read",
    "args": ["site"],
    "arg_help": {"site": "Which site"},
    "choices": {"site": ["blog", "docs"]},
    "script": SCRIPT,
    "instructions": "Run it.",
}


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    workspace = Workspace.init(tmp_path / ".keel", "Controls")
    install_tracker(workspace)
    box = Toolbox(workspace, client="mcp")
    box.call("draft_action", DRAFT)
    return box


def root(box: Toolbox) -> Path:
    return box.workspace.root


def status(box: Toolbox) -> str:
    return actions.get(root(box), "preview").status


def test_hints_and_choices_are_saved_in_the_action_file(box: Toolbox) -> None:
    text = (root(box) / "actions" / "preview.md").read_text(encoding="utf-8")
    assert "arg.site: Which site" in text and "choices.site: blog, docs" in text
    action = actions.get(root(box), "preview").action
    assert action is not None
    assert action.arg_help == {"site": "Which site"}
    assert action.choices == {"site": ("blog", "docs")}


def test_a_hint_or_choice_for_an_unknown_argument_is_refused(box: Toolbox) -> None:
    for key in ("arg_help", "choices"):
        bad = {"other": "x"} if key == "arg_help" else {"other": ["x"]}
        with pytest.raises(ToolError):
            box.call("draft_action", {**DRAFT, "id": "second", key: bad})


def test_editing_an_action_keeps_its_hints_and_choices(box: Toolbox) -> None:
    box.call(
        "draft_action",
        {"id": "preview", "edits": [{"in": "instructions", "old": "Run it.", "new": "Go."}]},
    )
    action = actions.get(root(box), "preview").action
    assert action is not None and action.choices == {"site": ("blog", "docs")}


def test_a_script_gets_its_arguments_as_environment_variables(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = actions.run(root(box), "preview", {"site": "blog"})
    assert result.output == {"args": {"site": "blog"}, "env": "blog"}
    monkeypatch.setenv("KEEL_ARG_SITE", "left over")
    assert actions.run(root(box), "preview").output == {"args": {}, "env": ""}


def test_a_value_outside_the_choices_is_refused(box: Toolbox) -> None:
    with pytest.raises(ValidationError, match="blog, docs"):
        actions.run(root(box), "preview", {"site": "other"})


def test_an_action_that_is_off_does_not_run_and_stays_off_when_saved_again(box: Toolbox) -> None:
    actions.switch(root(box), "preview", False, person=True, by="ui")
    assert status(box) == "off"
    with pytest.raises(ConflictError, match="switched off"):
        actions.run(root(box), "preview")
    saved = box.call("draft_action", {**DRAFT, "replace": True})
    assert saved["status"] == "off" and "switched off" in saved["next"]
    assert status(box) == "off"


def test_an_agent_cannot_switch_on_what_a_person_switched_off(box: Toolbox) -> None:
    actions.switch(root(box), "preview", False, person=True, by="ui")
    box.call("set_switch", {"kind": "action", "name": "preview", "on": False})  # changes nothing
    with pytest.raises(ToolError, match="switched off by the user"):
        box.call("set_switch", {"kind": "action", "name": "preview", "on": True})
    actions.switch(root(box), "preview", True, person=True, by="ui")
    assert status(box) == "approved"


def test_an_agent_can_switch_back_what_it_switched_off(box: Toolbox) -> None:
    box.call("set_switch", {"kind": "action", "name": "preview", "on": False})
    assert status(box) == "off"
    box.call("set_switch", {"kind": "action", "name": "preview", "on": True})
    assert status(box) == "approved"


def test_a_persons_off_replaces_an_agents(box: Toolbox) -> None:
    box.call("set_switch", {"kind": "action", "name": "preview", "on": False})
    actions.switch(root(box), "preview", False, person=True, by="ui")
    with pytest.raises(ToolError):
        box.call("set_switch", {"kind": "action", "name": "preview", "on": True})


def test_switching_off_removes_the_slash_command_and_on_brings_it_back(box: Toolbox) -> None:
    project = actions.project_of(root(box))
    actions.sync_commands(root(box), project)
    command = project / ".claude" / "commands" / "preview.md"
    assert command.is_file()
    box.call("set_switch", {"kind": "action", "name": "preview", "on": False})
    assert not command.exists()
    box.call("set_switch", {"kind": "action", "name": "preview", "on": True})
    assert command.is_file()


def test_a_listener_that_is_off_hears_nothing(box: Toolbox) -> None:
    box.call(
        "draft_action",
        {
            "id": "ears",
            "title": "Ears",
            "description": "Speaks after an add, for tests.",
            "tier": "read",
            "on": ["after_add"],
            "script": 'print(\'{"message": "heard"}\')',
        },
    )
    assert actions.dispatch(root(box), "after_add", {})
    actions.switch(root(box), "ears", False, person=True, by="ui")
    assert actions.dispatch(root(box), "after_add", {}) == []


def test_off_actions_are_listed_as_off_and_the_doctor_says_nothing(box: Toolbox) -> None:
    actions.switch(root(box), "preview", False, person=True, by="ui")
    [row] = box.call("list_actions")["actions"]
    assert row["status"] == "off" and row["off_by_user"] is True
    assert actions.problems(root(box)) == []


def test_removing_an_action_forgets_its_switch(box: Toolbox) -> None:
    actions.switch(root(box), "preview", False, person=True, by="ui")
    actions.remove(root(box), "preview")
    box.call("draft_action", DRAFT)
    assert status(box) == "approved"


def test_the_example_action_in_the_guide_can_be_copied_as_it_is(tmp_path: Path) -> None:
    guide = (Path(__file__).resolve().parents[2] / "docs" / "guide.md").read_text(encoding="utf-8")
    section = guide.split("## Actions and the Controls page")[1]
    example = section.split("```\n")[1]
    action = actions.parse("preview", example, tmp_path / "preview.md")
    assert action.background and action.args == ("site",)
    assert action.arg_help == {"site": "Which site to run"}
    assert action.choices == {"site": ("blog", "docs")}


def test_the_example_mode_in_the_guide_can_be_copied_as_it_is() -> None:
    guide = (Path(__file__).resolve().parents[2] / "docs" / "guide.md").read_text(encoding="utf-8")
    example = guide.split("## Modes (ways of working)")[1].split("```\n")[1]
    mode = modes.parse("review", example)
    assert mode.title == "Review" and mode.tier == "read"
