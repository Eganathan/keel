"""Actions: a Markdown file and a script, run only after a person approves the exact files."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from keel import actions
from keel.errors import ConflictError, ValidationError
from keel.store import Workspace

MANIFEST = """---
title: Echo
description: Prints what it is given, for tests.
tier: read
run: echo.py
args: name
timeout: 5
---
Say hello to the person, using the script.
"""
SCRIPT = """import json, sys
doc = json.load(sys.stdin)
print(json.dumps({"hello": doc["args"].get("name", "world")}))
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return Workspace.init(tmp_path / ".keel", "Actions").root


def put(
    root: Path, name: str = "echo", manifest: str = MANIFEST, script: str | None = SCRIPT
) -> Path:
    folder = root / "actions"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.md").write_text(manifest, encoding="utf-8")
    if script is not None:
        (folder / "echo.py").write_text(script, encoding="utf-8")
    return folder


def test_a_action_file_is_found_and_waits_for_approval(root: Path) -> None:
    put(root)
    [row] = actions.listing(root)
    assert row.id == "echo" and row.status == "unapproved" and row.action is not None
    assert row.action.title == "Echo" and row.action.tier == "read" and row.action.args == ("name",)
    assert row.action.timeout == 5 and "Say hello" in row.action.body


def test_nothing_runs_until_a_person_approves(root: Path) -> None:
    put(root)
    with pytest.raises(ConflictError) as caught:
        actions.run(root, "echo")
    assert "keel actions approve echo" in str(caught.value)
    assert not (root / "local" / "action-usage.json").exists()  # a refusal is not a run


def test_an_approved_action_runs_gets_its_arguments_and_is_counted_and_audited(root: Path) -> None:
    put(root)
    actions.approve(root, "echo", by="tester")
    result = actions.run(root, "echo", {"name": "Keel"})
    assert result.ok and result.output == {"hello": "Keel"} and result.exit_code == 0
    actions.run(root, "echo")
    counted = json.loads((root / "local" / "action-usage.json").read_text())["echo"]
    assert (
        counted["runs"] == 2
        and counted["failures"] == 0
        and counted["last_ok"] is True
        and counted["last_run"]
    )
    [row] = actions.listing(root)
    assert row.status == "approved" and row.runs == 2
    audit = [json.loads(line) for line in (root / "local" / "audit.jsonl").read_text().splitlines()]
    assert [e["tool"] for e in audit] == ["run_action", "run_action"] and audit[0]["item"] == "echo"
    assert "Keel" not in json.dumps(audit)  # the record names the action, never what it was given


@pytest.mark.parametrize("which", ["script", "manifest"])
def test_changing_either_file_switches_the_action_off_until_it_is_approved_again(
    root: Path, which: str
) -> None:
    folder = put(root)
    actions.approve(root, "echo")
    if which == "script":
        (folder / "echo.py").write_text(SCRIPT + "# a later edit\n", encoding="utf-8")
    else:
        (folder / "echo.md").write_text(MANIFEST + "More instructions.\n", encoding="utf-8")
    [row] = actions.listing(root)
    assert row.status == "changed"
    with pytest.raises(ConflictError) as caught:
        actions.run(root, "echo")
    assert "changed since you approved" in str(caught.value)
    actions.approve(root, "echo")
    assert actions.run(root, "echo").ok


def test_revoking_switches_it_off_and_asks_again(root: Path) -> None:
    put(root)
    actions.approve(root, "echo")
    assert actions.revoke(root, "echo") is True and actions.revoke(root, "echo") is False
    assert actions.get(root, "echo").status == "unapproved"


def test_a_failing_script_is_a_result_not_an_exception(root: Path) -> None:
    put(root, script="import sys\nsys.stderr.write('boom happened')\nsys.exit(3)\n")
    actions.approve(root, "echo")
    result = actions.run(root, "echo")
    assert not result.ok and result.exit_code == 3 and "boom happened" in (result.error or "")
    assert json.loads((root / "local" / "action-usage.json").read_text())["echo"]["failures"] == 1


def test_a_script_that_runs_too_long_is_stopped(root: Path) -> None:
    put(
        root,
        manifest=MANIFEST.replace("timeout: 5", "timeout: 1"),
        script="import time\ntime.sleep(30)\n",
    )
    actions.approve(root, "echo")
    result = actions.run(root, "echo")
    assert (
        not result.ok
        and "stopped after 1 seconds" in (result.error or "")
        and result.duration_ms < 5000
    )


def test_text_output_is_kept_and_an_arguments_name_must_be_declared(root: Path) -> None:
    put(root, script="print('just words')\n")
    actions.approve(root, "echo")
    assert actions.run(root, "echo").output == {"text": "just words"}
    with pytest.raises(ValidationError) as caught:
        actions.run(root, "echo", {"surprise": "x"})
    assert "surprise" in str(caught.value) and "name" in str(caught.value)


def test_a_action_with_no_script_is_only_instructions(root: Path) -> None:
    put(root, manifest=MANIFEST.replace("run: echo.py\n", ""), script=None)
    actions.approve(root, "echo")
    result = actions.run(root, "echo")
    assert result.ok and "Say hello" in result.output["instructions"]


@pytest.mark.parametrize(
    ("manifest", "reason"),
    [
        (MANIFEST.replace("tier: read\n", ""), "tier"),
        (MANIFEST.replace("run: echo.py", "run: ../../bin/sh"), "run"),
        (MANIFEST.replace("tier: read", "tier: root"), "tier"),
        (MANIFEST + "", "x"),  # placeholder replaced below
    ][:3],
)
def test_a_bad_manifest_is_listed_with_its_reason_and_never_approved(
    root: Path, manifest: str, reason: str
) -> None:
    put(root, manifest=manifest)
    [row] = actions.listing(root)
    assert row.status == "invalid" and row.action is None and reason in (row.problem or "")
    with pytest.raises(ValidationError):
        actions.approve(root, "echo")


def test_an_unknown_key_in_the_manifest_is_refused_so_a_typo_does_not_pass_silently(
    root: Path,
) -> None:
    put(root, manifest=MANIFEST.replace("tier: read", "tier: read\ntimout: 5"))
    assert actions.listing(root)[0].status == "invalid"


def test_a_script_that_is_named_but_missing_cannot_be_approved(root: Path) -> None:
    put(root, script=None)
    assert actions.listing(root)[0].status == "no-script"
    with pytest.raises(ConflictError):
        actions.approve(root, "echo")


def test_a_folder_action_is_approved_as_a_whole_including_helper_files(root: Path) -> None:
    folder = root / "actions" / "multi"
    folder.mkdir(parents=True)
    (folder / "action.md").write_text(MANIFEST.replace("echo.py", "main.py"), encoding="utf-8")
    (folder / "main.py").write_text("print('x')\n", encoding="utf-8")
    (folder / "helper.txt").write_text("v1\n", encoding="utf-8")
    actions.approve(root, "multi")
    assert actions.get(root, "multi").status == "approved"
    (folder / "helper.txt").write_text(
        "v2\n", encoding="utf-8"
    )  # a helper changed: not what was approved
    assert actions.get(root, "multi").status == "changed"
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__" / "main.pyc").write_bytes(b"cache")  # caches are not part of it
    actions.approve(root, "multi")
    (folder / "__pycache__" / "main.pyc").write_bytes(b"other cache")
    assert actions.get(root, "multi").status == "approved"


def test_the_doctor_reports_what_a_person_has_to_act_on(root: Path) -> None:
    put(root)
    assert [p.code for p in actions.problems(root)] == ["action-approval"]
    actions.approve(root, "echo")
    assert actions.problems(root) == []
    (root / "actions" / "echo.py").write_text("print(1)\n", encoding="utf-8")
    assert [p.code for p in actions.problems(root)] == ["action-changed"]
    (root / "actions" / "broken.md").write_text("no frontmatter", encoding="utf-8")
    assert {p.code for p in actions.problems(root)} == {"action-changed", "action-invalid"}


def test_the_review_text_shows_the_script_before_anyone_approves_it(root: Path) -> None:
    put(root)
    [row] = actions.listing(root)
    assert row.action is not None
    text = actions.review_text(row.action)
    assert (
        "declares tier: read" in text and "echo.py" in text and 'print(json.dumps({"hello"' in text
    )


def test_the_scripts_interpreter_is_the_one_running_keel_for_python(root: Path) -> None:
    put(root, script="import sys, json\nprint(json.dumps({'exe': sys.executable}))\n")
    actions.approve(root, "echo")
    assert actions.run(root, "echo").output == {"exe": sys.executable}


# -- the command and the doctor -----------------------------------------------------------------------------------


def keel_actions(
    root: Path, capsys: pytest.CaptureFixture[str], *words: str
) -> tuple[int, str, str]:
    from keel.cli import main

    capsys.readouterr()
    code = main(["actions", *words, "--workspace", str(root)])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_the_command_lists_and_runs_an_approved_action(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    put(root)
    code, out, _ = keel_actions(root, capsys)
    assert code == 0 and "echo" in out and "waiting for approval" in out
    code, _, err = keel_actions(root, capsys, "run", "echo")
    assert code == 1 and "keel actions approve echo" in err
    actions.approve(root, "echo")
    code, out, _ = keel_actions(root, capsys, "run", "echo", "--arg", "name=Keel")
    assert code == 0 and '"hello": "Keel"' in out
    code, out, _ = keel_actions(root, capsys, "list", "--json")
    assert json.loads(out)[0]["status"] == "approved" and json.loads(out)[0]["runs"] == 1


def test_an_agents_shell_has_no_terminal_so_it_cannot_approve(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    put(root)
    code, _, err = keel_actions(root, capsys, "approve", "echo")  # pytest's stdin is not a terminal
    assert code == 2 and "needs a terminal" in err
    assert actions.get(root, "echo").status == "unapproved"


def test_a_person_at_a_terminal_reads_the_files_and_types_the_id(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    put(root)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _="": "wrong")
    code, out, _ = keel_actions(root, capsys, "approve", "echo")
    assert (
        code == 1 and "not approved" in out and "declares tier: read" in out
    )  # it showed the files first
    monkeypatch.setattr("builtins.input", lambda _="": "echo")
    code, out, _ = keel_actions(root, capsys, "approve", "echo")
    assert code == 0 and actions.get(root, "echo").status == "approved"


def test_the_doctor_lists_action_findings_as_warnings(root: Path) -> None:
    from keel.doctor import diagnose

    put(root)
    found = [f for f in diagnose(root).findings if f.code.startswith("action")]
    assert [(f.severity, f.code) for f in found] == [("warning", "action-approval")]
    actions.approve(root, "echo")
    assert [f for f in diagnose(root).findings if f.code.startswith("action")] == []


def test_keel_run_is_the_short_way_to_run_a_action(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from keel.cli import main

    put(root)
    actions.approve(root, "echo", by="tester")
    assert main(["run", "echo", "--arg", "name=Keel", "--workspace", str(root)]) == 0
    assert "Keel" in capsys.readouterr().out


# -- slash commands as files, and removing an action ---------------------------------------------------------------


def command_file(project: Path, name: str = "echo") -> Path:
    return project / ".claude" / "commands" / f"{name}.md"


def test_an_approved_action_gets_a_command_file_and_an_unapproved_one_does_not(root: Path) -> None:
    put(root)
    project = root.parent
    assert actions.sync_commands(root, project) == []
    assert not command_file(project).exists()
    actions.approve(root, "echo", by="tester")
    assert actions.sync_commands(root, project) == ["created .claude/commands/echo.md"]
    text = command_file(project).read_text()
    assert "run_action" in text and "keel run echo" in text and "$ARGUMENTS" in text
    assert "Say hello to the person" in text and "keel-asset" in text
    assert actions.sync_commands(root, project) == []  # nothing to do the second time


def test_revoking_or_changing_an_action_takes_its_command_away(root: Path) -> None:
    put(root)
    project = root.parent
    actions.approve(root, "echo", by="tester")
    actions.sync_commands(root, project)
    actions.revoke(root, "echo")
    assert actions.sync_commands(root, project) == ["removed .claude/commands/echo.md"]
    assert not command_file(project).exists()


def test_a_command_file_a_person_wrote_or_edited_is_never_touched(root: Path) -> None:
    put(root)
    project = root.parent
    command_file(project).parent.mkdir(parents=True)
    command_file(project).write_text("my own command\n")
    actions.approve(root, "echo", by="tester")
    assert actions.sync_commands(root, project) == []
    assert command_file(project).read_text() == "my own command\n"
    command_file(project).unlink()
    actions.sync_commands(root, project)
    command_file(project).write_text(command_file(project).read_text() + "\nmy note\n")
    actions.revoke(root, "echo")
    assert actions.sync_commands(root, project) == []  # edited by hand: kept
    assert "my note" in command_file(project).read_text()


def test_a_listener_has_no_command(root: Path) -> None:
    put(root, manifest=MANIFEST.replace("args: name\n", "args: name\non: after_add\n"))
    actions.approve(root, "echo", by="tester")
    assert actions.sync_commands(root, root.parent) == []


def test_removing_an_action_deletes_its_files_approval_and_count(root: Path) -> None:
    folder = put(root)
    project = root.parent
    actions.approve(root, "echo", by="tester")
    actions.run(root, "echo")
    actions.sync_commands(root, project)
    gone = actions.remove(root, "echo")
    assert "echo.md" in gone and "echo.py" in gone
    assert not (folder / "echo.md").exists() and not (folder / "echo.py").exists()
    assert actions.listing(root) == []
    assert "echo" not in json.loads((root / "local" / "action-usage.json").read_text())
    assert "echo" not in json.loads((root / "local" / "actions.json").read_text())
    assert actions.sync_commands(root, project) == ["removed .claude/commands/echo.md"]


def test_removing_a_folder_action_removes_the_folder(root: Path) -> None:
    folder = root / "actions" / "box"
    folder.mkdir(parents=True)
    (folder / "action.md").write_text(MANIFEST.replace("run: echo.py\n", "run: go.py\n"))
    (folder / "go.py").write_text(SCRIPT)
    actions.remove(root, "box")
    assert not folder.exists()


def test_removing_an_unknown_action_says_so(root: Path) -> None:
    with pytest.raises(Exception, match="no action"):
        actions.remove(root, "nope")


def test_sync_writes_commands_and_remove_needs_a_person(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    put(root)
    actions.approve(root, "echo", by="tester")
    code, out, _ = keel_actions(root, capsys, "sync")
    assert code == 0 and "created .claude/commands/echo.md" in out
    assert command_file(root.parent).is_file()
    code, _, err = keel_actions(
        root, capsys, "remove", "echo"
    )  # no terminal here, as in an agent's shell
    assert code == 2 and "a person does it" in err
    assert (root / "actions" / "echo.md").is_file()


# -- check: the action's own tests, and a scaffold that passes them --------------------------------------------------

CASES: list[dict[str, Any]] = [
    {"name": "greets by name", "args": {"name": "Keel"}, "expect": {"output": {"hello": "Keel"}}},
    {"name": "has a default", "expect": {"contains": "world"}},
]


def with_tests(root: Path, cases: list[dict[str, Any]] = CASES) -> None:
    put(root, manifest=MANIFEST.replace("timeout: 5\n", "timeout: 5\ntests: echo.tests.json\n"))
    (root / "actions" / "echo.tests.json").write_text(json.dumps(cases), encoding="utf-8")


def test_check_reads_the_files_and_the_script_without_running_anything(root: Path) -> None:
    put(root, script="print('unfinished'\n")  # a syntax error
    report = actions.check(root, "echo")
    assert not report.ok
    assert any("syntax" in line.text for line in report.lines if not line.ok)
    assert not (root / "local" / "action-usage.json").exists()  # nothing ran


def test_the_declared_tests_run_only_once_a_person_has_approved(root: Path) -> None:
    with_tests(root)
    report = actions.check(root, "echo")
    assert report.ok and any("approve" in line.text for line in report.lines)
    assert not any("greets by name" in line.text for line in report.lines)
    actions.approve(root, "echo", by="tester")
    report = actions.check(root, "echo")
    assert report.ok
    assert sum("passed" in line.text for line in report.lines) == 2


def test_a_failing_declared_test_is_reported_with_what_it_got(root: Path) -> None:
    with_tests(
        root, [{"name": "wrong", "args": {"name": "A"}, "expect": {"output": {"hello": "B"}}}]
    )
    actions.approve(root, "echo", by="tester")
    report = actions.check(root, "echo")
    assert not report.ok
    failed = [line.text for line in report.lines if not line.ok]
    assert any("wrong" in text and "'A'" in text for text in failed)


def test_check_runs_do_not_count_as_uses(root: Path) -> None:
    with_tests(root)
    actions.approve(root, "echo", by="tester")
    actions.check(root, "echo")
    assert not (root / "local" / "action-usage.json").exists()


def test_the_tests_file_is_part_of_what_a_person_approves(root: Path) -> None:
    with_tests(root)
    actions.approve(root, "echo", by="tester")
    (root / "actions" / "echo.tests.json").write_text("[]", encoding="utf-8")
    assert actions.get(root, "echo").status == "changed"


def test_new_action_scaffolds_files_that_pass_check_once_approved(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = keel_actions(root, capsys, "new", "tidy", "--on", "after_add")
    assert code == 0 and "actions/tidy.md" in out
    row = actions.get(root, "tidy")
    assert row.action is not None and row.action.on == ("after_add",) and row.status == "unapproved"
    actions.approve(root, "tidy", by="tester")
    assert actions.check(root, "tidy").ok
    code, _, err = keel_actions(root, capsys, "new", "tidy")
    assert code == 1 and "already exists" in err


def test_check_from_the_command_line_exits_nonzero_when_it_fails(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    put(root, script="def broken(:\n")
    code, out, _ = keel_actions(root, capsys, "check", "echo")
    assert code == 1 and "syntax" in out
