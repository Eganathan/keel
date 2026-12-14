"""Switching a project's skills off and on, through Claude Code's own `skillOverrides` setting."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from keel import switches
from keel.errors import ConflictError, NotFoundError
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    workspace = Workspace.init(tmp_path / ".keel", "Skills")
    for name in ("release", "pages"):
        folder = tmp_path / ".claude" / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: other-{name}\ndescription: Does {name} things.\nmetadata:\n  type: x\n---\nBody.\n",
            encoding="utf-8",
        )
    return Toolbox(workspace, client="mcp")


def local(box: Toolbox) -> Path:
    return box.workspace.root.parent / ".claude" / "settings.local.json"


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def state(box: Toolbox) -> dict[str, str]:
    return {s.name: s.state for s in switches.skills(box.workspace.root)}


def test_skills_are_listed_by_folder_name(box: Toolbox) -> None:
    found = switches.skills(box.workspace.root)
    assert [(s.name, s.state, s.description) for s in found] == [
        ("pages", "on", "Does pages things."),
        ("release", "on", "Does release things."),
    ]


def test_off_is_written_to_the_local_settings_and_keeps_the_rest(box: Toolbox) -> None:
    local(box).write_text('{"permissions": {"allow": ["Bash(ls:*)"]}}', encoding="utf-8")
    switches.set_skill(box.workspace.root, "release", False, person=True, by="ui")
    assert read(local(box)) == {
        "permissions": {"allow": ["Bash(ls:*)"]},
        "skillOverrides": {"release": "off"},
    }
    switches.set_skill(box.workspace.root, "release", True, person=True, by="ui")
    assert read(local(box)) == {"permissions": {"allow": ["Bash(ls:*)"]}}


def test_a_linked_settings_file_stays_a_link(box: Toolbox, tmp_path: Path) -> None:
    real = tmp_path / "elsewhere.json"
    real.write_text("{}", encoding="utf-8")
    local(box).symlink_to(real)
    switches.set_skill(box.workspace.root, "pages", False, person=True, by="ui")
    assert local(box).is_symlink() and read(real) == {"skillOverrides": {"pages": "off"}}


def test_switching_on_brings_back_the_value_it_had(box: Toolbox) -> None:
    local(box).write_text('{"skillOverrides": {"release": "name-only"}}', encoding="utf-8")
    switches.set_skill(box.workspace.root, "release", False, person=True, by="ui")
    switches.set_skill(box.workspace.root, "release", True, person=True, by="ui")
    assert state(box)["release"] == "name-only"


def test_a_skill_off_in_the_shared_settings_is_switched_on_locally(box: Toolbox) -> None:
    shared = local(box).with_name("settings.json")
    shared.write_text('{"skillOverrides": {"release": "off"}}', encoding="utf-8")
    assert state(box)["release"] == "off"
    switches.set_skill(box.workspace.root, "release", True, person=True, by="ui")
    assert state(box)["release"] == "on"
    assert read(shared) == {"skillOverrides": {"release": "off"}}, "the shared file is not edited"


def test_the_users_own_settings_count_too(box: Toolbox) -> None:
    home = Path(os.environ["CLAUDE_CONFIG_DIR"])
    (home / "settings.json").write_text('{"skillOverrides": {"pages": "off"}}', encoding="utf-8")
    assert state(box)["pages"] == "off"


def test_an_agent_cannot_switch_on_what_it_did_not_switch_off(box: Toolbox) -> None:
    local(box).write_text('{"skillOverrides": {"release": "off"}}', encoding="utf-8")
    with pytest.raises(ToolError, match="switched off by the user"):
        box.call("set_switch", {"kind": "skill", "name": "release", "on": True})
    box.call("set_switch", {"kind": "skill", "name": "pages", "on": False})
    box.call("set_switch", {"kind": "skill", "name": "pages", "on": True})
    assert state(box) == {"pages": "on", "release": "off"}


def test_a_persons_off_holds_against_the_agent(box: Toolbox) -> None:
    switches.set_skill(box.workspace.root, "pages", False, person=True, by="ui")
    with pytest.raises(ToolError):
        box.call("set_switch", {"kind": "skill", "name": "pages", "on": True})


def test_the_agent_sees_the_skills(box: Toolbox) -> None:
    box.call("set_switch", {"kind": "skill", "name": "pages", "on": False})
    assert box.call("list_actions")["skills"] == [
        {"name": "pages", "on": False},
        {"name": "release", "on": True},
    ]


def test_an_unknown_skill_or_a_broken_settings_file_is_refused(box: Toolbox) -> None:
    with pytest.raises(NotFoundError):
        switches.set_skill(box.workspace.root, "../x", False, person=True, by="ui")
    local(box).write_text("{not json", encoding="utf-8")
    with pytest.raises(ConflictError, match="settings.local.json"):
        switches.set_skill(box.workspace.root, "pages", False, person=True, by="ui")
    assert local(box).read_text() == "{not json"
