"""Hooks: an approved action answers an event. One table and one kill switch for all of them, Claude Code's events beside
Keel's, one wired entry per Claude event, starter actions, and chaining with a depth limit."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import make_item

from keel import actions, carried, hookfast, hooks
from keel.cli import main
from keel.doctor import diagnose
from keel.errors import ConflictError
from keel.presets import install_tracker
from keel.store import Workspace, find_workspace
from keel.tools import Toolbox

PRINT = "import json\nprint(json.dumps({'message': 'careful'}))\n"
BLOCK = "import json\nprint(json.dumps({'block': True, 'reason': 'not now', 'message': 'no'}))\n"
TOUCH = (
    "import json, sys\nfrom pathlib import Path\n"
    "d = json.load(sys.stdin)\n"
    "(Path(d['workspace']).parent / (d['action'] + '.saw')).write_text(json.dumps(d['event']))\n"
    "print('{}')\n"
)
CRASH = "import sys\nsys.exit(2)\n"
SLOW = "import time\ntime.sleep(5)\n"


@pytest.fixture(autouse=True)
def own_pause(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests pause every hook: never in a Keel folder that anyone else reads, even when one is set."""
    monkeypatch.setenv("KEEL_HOME", str(tmp_path_factory.mktemp("hooks-home")))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    ws = Workspace.init(tmp_path / ".keel", "Hooks")
    install_tracker(ws)
    return ws.root


def make(
    root: Path,
    name: str,
    script: str = PRINT,
    *,
    on: str = "claude:post_tool_use",
    match: str = "",
    mode: str = "",
    timeout: int = 0,
    approve: bool = True,
) -> None:
    folder = root / "actions"
    folder.mkdir(exist_ok=True)
    lines = [f"title: {name}", "description: A test hook.", "tier: read", f"run: {name}.py"]
    lines.append(f"on: {on}")
    lines += [f"match: {match}"] if match else []
    lines += [f"mode: {mode}"] if mode else []
    lines += [f"timeout: {timeout}"] if timeout else []
    (folder / f"{name}.py").write_text(script, encoding="utf-8")
    (folder / f"{name}.md").write_text(
        "---\n" + "\n".join(lines) + "\n---\nBody.\n", encoding="utf-8"
    )
    if approve:
        actions.approve(root, name)


def edit(root: Path, tool: str = "Edit", path: str = "src/app.py") -> dict[str, Any]:
    project = root.parent
    return {
        "cwd": str(project),
        "tool_name": tool,
        "tool_input": {"file_path": str(project / path)},
    }


def settings(root: Path, name: str = "settings.local.json") -> dict[str, Any]:
    path = root.parent / ".claude" / name
    found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return found


def rows(root: Path) -> dict[tuple[str, str], dict[str, Any]]:
    return {(r["event"], r["action"]): r for r in hooks.table(root)["rows"]}


# -- the manifest ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "on,match,mode",
    [
        ("claude:stop", "tool=Edit", ""),  # stop has no tool
        ("claude:post_tool_use", "collection=todos", ""),
        ("after_move", "path=*.py", ""),
        ("claude:post_tool_use", "", "block"),  # the tool already ran
        ("claude:notification", "", "block"),
        ("claude:nope", "", ""),
        ("after_action:Bad Name", "", ""),
    ],
)
def test_a_manifest_that_could_never_work_is_invalid(
    root: Path, on: str, match: str, mode: str
) -> None:
    make(root, "bad", on=on, match=match, mode=mode, approve=False)
    assert actions.get(root, "bad").status == "invalid"


@pytest.mark.parametrize(
    "on,mode",
    [
        ("claude:pre_tool_use", "block"),
        ("claude:prompt_submit", "block"),
        ("claude:stop", "block"),
        ("claude:session_start", ""),
        ("after_action:first", ""),
    ],
)
def test_claude_events_and_chaining_are_accepted(root: Path, on: str, mode: str) -> None:
    make(root, "good", on=on, mode=mode)
    assert actions.get(root, "good").status == "approved"


# -- answering Claude Code ---------------------------------------------------------------------------------------


def test_a_blocking_action_denies_a_tool_call_with_its_reason(root: Path) -> None:
    make(root, "gate", BLOCK, on="claude:pre_tool_use", mode="block")
    out = hooks.claude_answer(root, "pre_tool_use", edit(root))
    assert out is not None
    specific = out["hookSpecificOutput"]
    assert specific["hookEventName"] == "PreToolUse" and specific["permissionDecision"] == "deny"
    assert "gate" in specific["permissionDecisionReason"]
    assert "not now" in specific["permissionDecisionReason"]


def test_an_advising_action_only_adds_context_even_when_it_asks_to_block(root: Path) -> None:
    make(root, "note", BLOCK, on="claude:pre_tool_use")
    out = hooks.claude_answer(root, "pre_tool_use", edit(root))
    assert out is not None and "permissionDecision" not in out["hookSpecificOutput"]
    assert "no" in out["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize(
    "event,name",
    [
        ("post_tool_use", "PostToolUse"),
        ("session_start", "SessionStart"),
        ("prompt_submit", "UserPromptSubmit"),
    ],
)
def test_context_is_added_on_the_events_that_take_it(root: Path, event: str, name: str) -> None:
    make(root, "note", on=f"claude:{event}")
    out = hooks.claude_answer(root, event, {"cwd": str(root.parent)})
    assert out == {
        "hookSpecificOutput": {"hookEventName": name, "additionalContext": "note: careful"}
    }


@pytest.mark.parametrize("event", ["stop", "notification"])
def test_advice_at_stop_or_notification_is_shown_and_does_not_continue_claude(
    root: Path, event: str
) -> None:
    make(root, "note", on=f"claude:{event}")
    assert hooks.claude_answer(root, event, {}) == {"systemMessage": "note: careful"}


@pytest.mark.parametrize("event", ["stop", "prompt_submit"])
def test_blocking_stop_and_prompt(root: Path, event: str) -> None:
    make(root, "gate", BLOCK, on=f"claude:{event}", mode="block")
    out = hooks.claude_answer(root, event, {})
    assert out is not None and out["decision"] == "block" and "not now" in out["reason"]


def test_a_stop_is_not_blocked_a_second_time_in_a_row(root: Path) -> None:
    make(root, "gate", BLOCK, on="claude:stop", mode="block")
    out = hooks.claude_answer(root, "stop", {"stop_hook_active": True})
    assert out is None or "decision" not in out


def test_match_narrows_by_tool_and_path(root: Path) -> None:
    make(root, "note", match="tool=Edit|Write, path=src/*.py")
    assert hooks.claude_answer(root, "post_tool_use", edit(root)) is not None
    assert hooks.claude_answer(root, "post_tool_use", edit(root, "Write")) is not None
    assert hooks.claude_answer(root, "post_tool_use", edit(root, "Read")) is None
    assert hooks.claude_answer(root, "post_tool_use", edit(root, path="README.md")) is None


def test_the_payload_reaches_the_script_on_stdin_as_data(root: Path) -> None:
    make(root, "see", TOUCH)
    hostile = "$(touch pwned); `touch pwned`"
    hooks.claude_answer(
        root, "post_tool_use", {"tool_name": "Bash", "tool_input": {"command": hostile}}
    )
    seen = json.loads((root.parent / "see.saw").read_text(encoding="utf-8"))
    assert seen["event"] == "claude:post_tool_use" and seen["tool"] == "Bash"
    assert seen["payload"]["tool_input"]["command"] == hostile
    assert not (root.parent / "pwned").exists()


def test_unapproved_and_changed_actions_never_run(root: Path) -> None:
    make(root, "see", TOUCH, approve=False)
    assert hooks.claude_answer(root, "post_tool_use", edit(root)) is None
    actions.approve(root, "see")
    (root / "actions" / "see.py").write_text(TOUCH + "\n# edited\n", encoding="utf-8")
    assert hooks.claude_answer(root, "post_tool_use", edit(root)) is None
    assert not (root.parent / "see.saw").exists()


@pytest.mark.parametrize("script", [CRASH, SLOW])
def test_a_broken_or_slow_action_is_silent(root: Path, script: str) -> None:
    make(root, "bad", script, on="claude:pre_tool_use", mode="block", timeout=1)
    assert hooks.claude_answer(root, "pre_tool_use", edit(root)) is None
    assert rows(root)[("claude:pre_tool_use", "bad")]["failed"] == 1


def test_an_action_that_cannot_start_does_not_lose_the_others(root: Path) -> None:
    make(root, "gate", BLOCK, on="claude:pre_tool_use", mode="block")
    folder = root / "actions"
    (folder / "aaa.bin").write_text("x", encoding="utf-8")  # not executable, no known suffix
    (folder / "aaa.md").write_text(
        "---\ntitle: a\ndescription: d\ntier: read\nrun: aaa.bin\non: claude:pre_tool_use\n---\n",
        encoding="utf-8",
    )
    actions.approve(root, "aaa")
    out = hooks.claude_answer(root, "pre_tool_use", edit(root))
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def run_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stdin: str, *argv: str
) -> tuple[int, str]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    capsys.readouterr()
    code = main(list(argv))
    return code, capsys.readouterr().out


def test_the_command_claude_runs_finds_the_workspace_and_answers(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make(root, "note")
    monkeypatch.delenv("KEEL_WORKSPACE", raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root.parent))
    code, out = run_cli(
        monkeypatch, capsys, json.dumps(edit(root)), "hooks", "claude", "post_tool_use"
    )
    assert code == 0 and "careful" in json.loads(out)["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize(
    "stdin,event", [("not json", "post_tool_use"), ("[1]", "stop"), ("{}", "from_the_future")]
)
def test_the_command_fails_open(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stdin: str,
    event: str,
) -> None:
    monkeypatch.setenv("KEEL_WORKSPACE", str(root))
    assert run_cli(monkeypatch, capsys, stdin, "hooks", "claude", event) == (0, "")


def test_no_workspace_is_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("KEEL_WORKSPACE", raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    assert run_cli(monkeypatch, capsys, "{}", "hooks", "claude", "stop") == (0, "")


# -- wiring into Claude Code's settings ---------------------------------------------------------------------------


def test_one_entry_is_written_only_for_events_an_approved_action_uses(root: Path) -> None:
    make(root, "waiting", on="claude:stop", approve=False)
    assert not (root.parent / ".claude" / "settings.local.json").exists()
    make(root, "one", match="tool=Edit|Write")
    make(root, "two", match="tool=Bash", timeout=60)
    found = settings(root)["hooks"]
    assert list(found) == ["PostToolUse"]
    (group,) = found["PostToolUse"]
    assert group["matcher"] == "Bash|Edit|Write"
    (hook,) = group["hooks"]
    assert hook["command"] == hooks.command("post_tool_use")
    assert "-P -m keel.hookfast claude post_tool_use || exit 0" in hook["command"]
    assert hook["timeout"] > 60 + actions.DEFAULT_TIMEOUT
    assert hooks.sync_claude(root) == []  # nothing to do the second time


def test_an_action_for_any_tool_drops_the_matcher(root: Path) -> None:
    make(root, "one", match="tool=Edit")
    make(root, "two")
    assert "matcher" not in settings(root)["hooks"]["PostToolUse"][0]


def test_the_persons_own_settings_are_kept_and_off_removes_ours(root: Path) -> None:
    path = root.parent / ".claude" / "settings.local.json"
    path.parent.mkdir()
    mine = {"type": "command", "command": "echo mine"}
    before = {"permissions": {"allow": []}, "hooks": {"Stop": [{"hooks": [mine]}]}}
    path.write_text(json.dumps(before), encoding="utf-8")
    make(root, "note", on="claude:stop")
    assert len(settings(root)["hooks"]["Stop"]) == 2
    actions.switch(root, "note", False, person=True, by="test")
    assert settings(root) == before
    actions.switch(root, "note", True, person=True, by="test")
    assert len(settings(root)["hooks"]["Stop"]) == 2
    actions.remove(root, "note")
    assert settings(root) == before


def test_settings_that_cannot_be_read_are_left_alone(root: Path) -> None:
    path = root.parent / ".claude" / "settings.local.json"
    path.parent.mkdir()
    path.write_text("{not json", encoding="utf-8")
    make(root, "note")
    assert path.read_text(encoding="utf-8") == "{not json"
    assert "fix it by hand" in hooks.sync_claude(root)[0]


# -- the table, the test run and the kill switch -----------------------------------------------------------------


def test_the_table_counts_fired_blocked_failed_and_time(root: Path) -> None:
    make(root, "gate", BLOCK, on="claude:pre_tool_use", mode="block")
    make(root, "waiting", on="after_move", approve=False)
    hooks.claude_answer(root, "pre_tool_use", edit(root))
    hooks.claude_answer(root, "pre_tool_use", edit(root))
    found = rows(root)
    gate = found[("claude:pre_tool_use", "gate")]
    assert (gate["status"], gate["fired"], gate["blocked"], gate["failed"]) == ("approved", 2, 2, 0)
    assert gate["average_ms"] > 0
    assert found[("after_move", "waiting")]["status"] == "unapproved"
    assert found[("after_move", "waiting")]["average_ms"] is None


def test_keel_events_are_counted_too(root: Path) -> None:
    ws = Workspace.open(root)
    ws.add_item(make_item("a", collection="todos", title="A", fields={"project": "web"}))
    make(root, "gate", BLOCK, on="before_move", mode="block")
    with pytest.raises(Exception, match="not now"):
        Toolbox(ws, client="mcp").call(
            "move_item", {"collection": "todos", "id": "a", "to_state": "in-progress"}
        )
    assert rows(root)[("before_move", "gate")]["blocked"] == 1


def test_slow_lists_actions_averaging_over_a_second(root: Path) -> None:
    make(root, "slowish", on="claude:stop")
    make(root, "quick", on="claude:stop")
    for ms in (900, 1500):
        actions.count_hook(root, "claude:stop", "slowish", blocked=False, failed=False, ms=ms)
    actions.count_hook(root, "claude:stop", "quick", blocked=False, failed=False, ms=20)
    assert hooks.slow(root) == [
        {"event": "claude:stop", "action": "slowish", "average_ms": 1200, "fired": 2}
    ]


def test_a_test_run_shows_what_would_run_and_changes_nothing(root: Path) -> None:
    make(root, "see", TOUCH, match="tool=Edit")
    make(root, "other", match="tool=Bash")
    make(root, "waiting", approve=False)
    found = hooks.dry_run(root, "claude:post_tool_use")
    would = {a["action"]: a["would_run"] for a in found["actions"]}
    assert would == {"see": True, "other": False, "waiting": False}
    assert found["sample"]["tool"] == "Edit"
    again = hooks.dry_run(root, "claude:post_tool_use", {"tool": "Bash"})
    assert {a["action"] for a in again["actions"] if a["would_run"]} == {"other"}
    assert not (root.parent / "see.saw").exists()
    assert rows(root)[("claude:post_tool_use", "see")]["fired"] == 0


def test_pause_stops_every_hook_and_a_persons_pause_needs_a_person(root: Path) -> None:
    make(root, "see", TOUCH, on="claude:stop, after_move, session_start")
    hooks.pause(by="me", person=True)
    assert hooks.claude_answer(root, "stop", {}) is None
    assert actions.dispatch(root, "after_move", {}) == []
    assert actions.session_sections(root) == []
    assert not (root.parent / "see.saw").exists()
    assert hooks.table(root)["paused"]
    hooks.pause(by="agent", person=False)  # does not make it an agent's pause
    with pytest.raises(ConflictError):
        hooks.resume(person=False)
    assert hooks.resume(person=True)
    hooks.claude_answer(root, "stop", {})
    assert (root.parent / "see.saw").exists()


def test_the_commands(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make(root, "note")
    where = ("--workspace", str(root))
    code, out = run_cli(monkeypatch, capsys, "", "hooks", *where)
    assert code == 0 and "claude:post_tool_use" in out and "note" in out and "avg ms" in out
    code, out = run_cli(monkeypatch, capsys, "", "hooks", "test", "claude:post_tool_use", *where)
    assert code == 0 and "would run" in out
    code, out = run_cli(monkeypatch, capsys, "", "hooks", "pause")
    assert code == 0 and hooks.paused()
    code, out = run_cli(monkeypatch, capsys, "", "hooks", "list", *where)
    assert "PAUSED" in out


# -- starter actions ----------------------------------------------------------------------------------------------


def fake_notifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test shows a real notification: both notifiers are replaced by one that records its arguments."""
    folder = tmp_path / "bin"
    folder.mkdir()
    seen = tmp_path / "notified"
    for name in ("osascript", "notify-send"):
        path = folder / name
        path.write_text(f'#!/bin/sh\necho "$@" >> "{seen}"\n', encoding="utf-8")
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return seen


@pytest.mark.parametrize("name", ["daily", "stacking-guard", "finish-notice", "log-edits"])
def test_a_starter_is_added_unapproved_and_passes_its_check_once_approved(
    root: Path, name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = fake_notifier(tmp_path, monkeypatch)
    assert actions.add_starter(root, name).status == "unapproved"
    assert not (root.parent / ".claude" / "settings.local.json").exists()
    actions.approve(root, name)
    report = actions.check(root, name)
    assert report.ok, [line.text for line in report.lines if not line.ok]
    assert not seen.exists()  # a check never notifies
    with pytest.raises(ConflictError):
        actions.add_starter(root, name)


@pytest.mark.skipif(sys.platform == "win32", reason="the notifiers are macOS and Linux")
def test_the_finish_notice_notifies_and_the_edit_log_records(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = fake_notifier(tmp_path, monkeypatch)
    for name in ("finish-notice", "log-edits"):
        actions.add_starter(root, name)
        actions.approve(root, name)
    assert hooks.claude_answer(root, "stop", {}) is None
    assert "Claude Code finished" in seen.read_text(encoding="utf-8")
    assert hooks.claude_answer(root, "post_tool_use", edit(root)) is None
    (line,) = (root / "local" / "edits.log").read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["path"] == "src/app.py"


def test_add_from_the_command_line(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    where = ("--workspace", str(root))
    code, out = run_cli(monkeypatch, capsys, "", "actions", "add", "log-edits", *where)
    assert code == 0 and "approve" in out
    assert actions.get(root, "log-edits").status == "unapproved"
    code, _ = run_cli(monkeypatch, capsys, "", "actions", "add", "nothing", *where)
    assert code == 1


@pytest.mark.parametrize("event", ["claude:post_tool_use", "claude:stop", "after_action:x"])
def test_a_new_hook_action_passes_its_check(root: Path, event: str) -> None:
    actions.scaffold(root, "mine", (event,))
    assert actions.check(root, "mine").ok
    actions.approve(root, "mine")
    assert actions.check(root, "mine").ok
    assert actions.run(root, "mine", event={"event": event}).ok


# -- approvals that came with the repository ----------------------------------------------------------------------


def test_a_committed_local_folder_approves_nothing(root: Path, tmp_path: Path) -> None:
    make(root, "see", TOUCH, on="claude:session_start, session_start, after_move")
    clone = tmp_path / "clone"
    shutil.copytree(root.parent / ".keel", clone / ".keel")  # as a clone would bring it
    for args in (["init", "-q"], ["add", "-f", ".keel/local/actions.json"]):
        subprocess.run(["git", "-C", str(clone), *args], check=True)
    theirs = clone / ".keel"
    assert actions.get(theirs, "see").status == "unapproved"
    assert hooks.claude_answer(theirs, "session_start", {}) is None
    assert actions.session_sections(theirs) == []
    assert actions.dispatch(theirs, "after_move", {}) == []
    with pytest.raises(ConflictError):
        actions.run(theirs, "see")
    with pytest.raises(ConflictError, match="git tracks"):
        actions.approve(theirs, "see")
    assert hooks.sync_claude(theirs) == []
    assert not (clone / "see.saw").exists() and not (clone / ".claude").exists()

    # untracking the folder does not bring those approvals back to life
    subprocess.run(
        ["git", "-C", str(clone), "rm", "-q", "-r", "--cached", ".keel/local"], check=True
    )
    carried.carried.cache_clear()
    assert actions.get(theirs, "see").status == "unapproved"
    make(
        theirs, "mine", on="after_move"
    )  # the owner's own approval, written beside nothing of theirs
    assert actions.get(theirs, "mine").status == "approved"
    assert actions.get(theirs, "see").status == "unapproved"
    actions.approve(theirs, "see")
    assert actions.get(theirs, "see").status == "approved"


# -- chaining -----------------------------------------------------------------------------------------------------


def test_an_action_runs_after_another(root: Path) -> None:
    make(root, "first", on="claude:stop")
    make(root, "second", TOUCH, on="after_action:first")
    result = actions.run(root, "first")
    assert [o.action for o in result.chained] == ["second"]
    seen = json.loads((root.parent / "second.saw").read_text(encoding="utf-8"))
    assert seen["id"] == "first" and seen["output"] == {"message": "careful"}
    assert rows(root)[("after_action:first", "second")]["fired"] == 1


def test_a_chain_stops_at_the_depth_limit(root: Path) -> None:
    make(root, "a0", TOUCH, on="claude:stop")
    for number in range(1, 6):
        make(root, f"a{number}", TOUCH, on=f"after_action:a{number - 1}")
    actions.run(root, "a0")
    assert sorted(p.stem for p in root.parent.glob("*.saw")) == ["a0", "a1", "a2", "a3"]


def test_a_chain_cannot_loop(root: Path) -> None:
    make(root, "ping", on="after_action:pong")
    make(root, "pong", on="after_action:ping")
    actions.run(root, "ping")
    assert actions.get(root, "ping").runs == 1 and actions.get(root, "pong").runs == 1


def test_a_failed_or_unapproved_or_paused_chain_does_not_run(root: Path) -> None:
    make(root, "bad", CRASH, on="claude:stop")
    make(root, "after-bad", TOUCH, on="after_action:bad")
    make(root, "good", on="claude:stop")
    make(root, "after-good", TOUCH, on="after_action:good", approve=False)
    actions.run(root, "bad")
    actions.run(root, "good")
    actions.approve(root, "after-good")
    hooks.pause(by="me", person=True)
    actions.run(root, "good")
    assert not list(root.parent.glob("*.saw"))


# -- the fast path, the local settings file and the doctor --------------------------------------------------------


def fast(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    root: Path,
    event: str,
    payload: dict[str, Any],
) -> str:
    monkeypatch.delenv("KEEL_WORKSPACE", raising=False)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root.parent))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    capsys.readouterr()
    assert hookfast.main(["claude", event]) == 0
    return capsys.readouterr().out


def test_the_fast_path_loads_nothing_when_no_action_wants_the_event(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make(root, "note", match="tool=Edit|Write, path=src/*.py")
    monkeypatch.setattr(hooks, "claude_answer", lambda *a: pytest.fail("Keel was loaded"))
    assert fast(monkeypatch, capsys, root, "stop", {}) == ""
    assert fast(monkeypatch, capsys, root, "post_tool_use", edit(root, "Read")) == ""
    assert fast(monkeypatch, capsys, root, "post_tool_use", edit(root, path="a.md")) == ""


def test_the_fast_path_never_believes_an_old_index(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make(root, "note", match="tool=Edit")
    assert "careful" in fast(monkeypatch, capsys, root, "post_tool_use", edit(root))
    monkeypatch.setattr(actions, "_rewire", lambda root: None)  # a change nobody told the index
    make(root, "later", on="claude:stop")
    assert "careful" in fast(monkeypatch, capsys, root, "stop", {})
    assert hookfast.index_path(root).is_file()
    assert not str(hookfast.index_path(root)).startswith(str(root))
    hookfast.index_path(root).write_text("not json", encoding="utf-8")
    assert "careful" in fast(monkeypatch, capsys, root, "stop", {})


def test_the_fast_path_runs_as_claude_code_runs_it_and_without_the_heavy_modules(
    root: Path,
) -> None:
    make(root, "note", match="tool=Edit")
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root.parent)}
    env.pop("KEEL_WORKSPACE", None)
    env.pop("KEEL_PLUGIN", None)

    def ran(payload: dict[str, Any]) -> str:
        done = subprocess.run(
            hooks.command("post_tool_use"),
            shell=True,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        return done.stdout

    assert "careful" in ran(edit(root))
    assert ran(edit(root, "Read")) == ""
    probe = (
        "import sys, io; sys.stdin = io.StringIO('{}'); from keel import hookfast; "
        "hookfast.main(['claude', 'stop']); "
        "print([m for m in ('keel.actions', 'keel.store', 'jsonschema') if m in sys.modules])"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, env=env, check=True
    )
    assert done.stdout.strip() == "[]"


def test_both_ways_of_finding_the_workspace_agree(root: Path, tmp_path: Path) -> None:
    deep = root.parent / "a" / "b"
    deep.mkdir(parents=True)
    for start in (root, root.parent, deep, tmp_path.parent):
        assert hookfast.workspace_above(str(start)) == find_workspace(start)


def test_an_entry_in_the_shared_settings_is_moved_to_the_local_ones(root: Path) -> None:
    shared = root.parent / ".claude" / "settings.json"
    shared.parent.mkdir()
    mine = {"type": "command", "command": "echo mine"}
    old = {"type": "command", "command": "keel hooks claude stop || exit 0", "timeout": 20}
    shared.write_text(
        json.dumps({"hooks": {"Stop": [{"hooks": [old]}, {"hooks": [mine]}]}}), encoding="utf-8"
    )
    make(root, "note", on="claude:stop")
    assert settings(root, "settings.json") == {"hooks": {"Stop": [{"hooks": [mine]}]}}
    assert settings(root)["hooks"]["Stop"][0]["hooks"][0]["command"] == hooks.command("stop")


def test_the_doctor_says_a_hook_is_slow_in_one_line(root: Path) -> None:
    make(root, "one", on="claude:stop")
    make(root, "two", on="after_move")
    assert not [f for f in diagnose(root).findings if f.code == "hook-slow"]
    for name, event in (("one", "claude:stop"), ("two", "after_move")):
        actions.count_hook(root, event, name, blocked=False, failed=False, ms=4000)
    (found,) = [f for f in diagnose(root).findings if f.code == "hook-slow"]
    assert "one" in found.message and "two" in found.message and "keel hooks" in found.message
