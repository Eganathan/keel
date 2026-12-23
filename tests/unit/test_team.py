"""The rules code keeps whatever a model says: the kind of work, the model per role, interface files and checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from keel import team


@pytest.mark.parametrize(
    "line", ["KIND: ui", "**KIND:** ui", "kind : UI", "- KIND: ui (a new page)"]
)
def test_the_kind_is_read_from_a_brief(line: str) -> None:
    assert team.read_brief(f"text\n{line}\nmore")[0] == "ui"


def test_the_owners_model_wins_and_only_climbs_the_ladder() -> None:
    assert team.model_for({}, "", {}, "planner", 0) == "opus"
    assert team.model_for({"worker": "claude:haiku"}, "", {}, "worker", 0) == "haiku"
    assert team.model_for({}, "haiku", {}, "worker", 0) == "haiku"
    assert team.model_for({}, "", {"worker": "haiku"}, "worker", 0) == "sonnet"  # never lowered
    assert team.model_for({}, "", {}, "planner", 2) == "opus"  # nothing above is taken by itself
    assert (
        team.model_for({"worker": "fable"}, "", {}, "worker", 2) == "fable"
    )  # the owner's own choice
    with pytest.raises(ValueError, match="not an engine"):
        team.model_for({"worker": "gemini:pro"}, "", {}, "worker", 0)


def test_interface_and_dependency_files_are_told_apart() -> None:
    assert team.touches_interface(["src/app.css"]) and team.touches_interface(["ui/static/app.js"])
    assert not team.touches_interface(["src/store.py", "tests/ui/test_page.html", "cli/main.js"])
    assert team.dependency_files(["a/package.json", "go.mod", "x.py"]) == [
        "a/package.json",
        "go.mod",
    ]


def test_the_check_is_the_owners_command_or_read_from_the_project(tmp_path: Path) -> None:
    assert team.check_command(tmp_path, "") == []
    (tmp_path / "package.json").write_text('{"scripts": {"test": "node t.js"}}')
    assert team.check_command(tmp_path, "") == ["npm", "test"]
    assert team.check_command(tmp_path, "make check") == ["make", "check"]
    assert team.run_check(tmp_path, ["true"]) == ""
    assert "exit 1" in team.run_check(tmp_path, ["false"])
    assert "could not be run" in team.run_check(tmp_path, ["no-such-program-here"])
