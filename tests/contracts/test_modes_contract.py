"""The modes guarantee (issue #30): your file wins, and Keel only rewrites what it generated.

A project with a mode of its own, a fork of a built-in and a command file written by hand comes through
`keel upgrade` and `keel update-agent` byte for byte; a new release that changes a built-in does not touch a fork;
a generated file a person edited is kept; a file a person wrote under a name Keel would generate is skipped; and
nothing Keel does deletes a mode, a skill or a command. This is a fixture-style test: the workspace is built here,
not copied from a released version.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from keel import modes, modes_builtin
from keel.cli import main

OWN_MODE = (
    "---\ntitle: Standup\ndescription: Prepare the daily standup\n---\nList what moved yesterday.\n"
)
HAND_COMMAND = "Hand-written: ship it carefully.\n"
CLASH = "---\ndescription: my own audit\n---\nMy audit steps, not Keel's.\n"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["init-agent", "--write", "all"]) == 0
    root = tmp_path / ".keel" / "modes"
    root.mkdir()
    (root / "standup.md").write_text(OWN_MODE, encoding="utf-8")
    assert main(["modes", "fork", "review"]) == 0
    commands = tmp_path / ".claude" / "commands"
    commands.mkdir(parents=True)
    (commands / "ship.md").write_text(HAND_COMMAND, encoding="utf-8")
    (commands / "audit.md").write_text(CLASH, encoding="utf-8")  # a name Keel would generate
    return tmp_path


def snapshot(project: Path) -> dict[str, bytes]:
    keep = [project / ".keel" / "modes", project / ".claude" / "commands"]
    return {
        str(p.relative_to(project)): p.read_bytes()
        for base in keep
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


def test_user_files_come_through_sync_upgrade_and_update_agent_byte_for_byte(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["modes", "sync", "--write"]) == 0
    capsys.readouterr()
    mine = {
        ".keel/modes/standup.md": OWN_MODE.encode(),
        ".claude/commands/ship.md": HAND_COMMAND.encode(),
        ".claude/commands/audit.md": CLASH.encode(),
        ".keel/modes/review.md": (project / ".keel/modes/review.md").read_bytes(),
    }
    for command in (
        ["upgrade"],
        ["update-agent"],
        ["update-agent", "--force"],
        ["upgrade", "--force"],
    ):
        assert main(command) == 0, command
        after = snapshot(project)
        for name, content in mine.items():
            assert after[name] == content, f"{name} changed by keel {' '.join(command)}"
    out = capsys.readouterr().out
    assert "audit.md" in out and "yours" in out  # the skipped clash was reported


def test_a_new_release_changes_a_built_in_without_touching_a_fork(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = project / ".keel"
    fork = root / "modes" / "review.md"
    before = fork.read_bytes()
    assert modes.get(root, "review").changed is False
    newer = modes_builtin.BUILTIN["review"].replace("Correctness", "Correctness and intent")
    assert newer != modes_builtin.BUILTIN["review"]
    monkeypatch.setitem(modes_builtin.BUILTIN, "review", newer)
    assert main(["upgrade"]) == 0
    assert main(["update-agent"]) == 0
    assert fork.read_bytes() == before
    forked = modes.get(root, "review")
    assert forked.source == "forked" and forked.changed is True
    assert "intent" in modes.diff(root, "review")


def test_a_generated_file_a_person_edited_is_kept_and_an_unedited_one_is_refreshed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["modes", "sync", "--write"]) == 0
    commands = project / ".claude" / "commands"
    edited, plain = commands / "plan.md", commands / "dev.md"
    edited.write_text(
        edited.read_text(encoding="utf-8") + "\nMy own extra line.\n", encoding="utf-8"
    )
    kept, old = edited.read_bytes(), plain.read_bytes()
    for mode_id in ("plan", "dev"):
        monkeypatch.setitem(
            modes_builtin.BUILTIN, mode_id, modes_builtin.BUILTIN[mode_id] + "\n- A new step.\n"
        )
    capsys.readouterr()
    assert main(["update-agent"]) == 0
    out = capsys.readouterr().out
    assert edited.read_bytes() == kept and "kept" in out and "plan.md" in out
    assert plain.read_bytes() != old and b"A new step" in plain.read_bytes()


def test_a_file_with_a_generated_name_that_a_person_wrote_is_never_overwritten(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["modes", "sync"]) == 0  # the preview
    assert "audit.md" in capsys.readouterr().out
    assert not (project / ".claude" / "commands" / "plan.md").exists()  # a preview writes nothing
    assert main(["modes", "sync", "--write"]) == 0
    assert (project / ".claude" / "commands" / "audit.md").read_text(encoding="utf-8") == CLASH
    assert (project / ".claude" / "commands" / "plan.md").is_file()


def test_keel_never_deletes_a_mode_a_skill_or_a_command(project: Path) -> None:
    assert main(["modes", "sync", "--write"]) == 0
    (project / ".keel" / "modes" / "standup.md").unlink()  # the person removes a mode
    before = {p.name for p in (project / ".claude" / "commands").iterdir()}
    skills = set((project / ".claude" / "skills").rglob("SKILL.md"))
    assert main(["upgrade"]) == 0 and main(["update-agent", "--force"]) == 0
    assert main(["modes", "sync", "--write"]) == 0
    assert {p.name for p in (project / ".claude" / "commands").iterdir()} >= before
    assert skills <= set((project / ".claude" / "skills").rglob("SKILL.md"))
    assert (project / ".keel" / "modes" / "review.md").is_file()
