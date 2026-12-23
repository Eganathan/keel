"""Automatic capture: when an agent stops with work done and nothing recorded, Keel records it from signals that
already exist (the changed files, the first prompt, the last reply). Fake data only."""

from __future__ import annotations

import io
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.agents import apply_session_hook
from keel.capture import record_stop
from keel.cli import main
from keel.presets import install_tracker
from keel.store import Workspace
from keel.wiring import STOP_COMMAND


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def ws(project: Path) -> Workspace:
    workspace = Workspace.init(project / ".keel", "Capture")
    install_tracker(workspace)
    return workspace


def event(project: Path, **extra: object) -> dict[str, object]:
    transcript = project / "t.jsonl"
    transcript.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "Fix the login page"}})
        + "\n",
        encoding="utf-8",
    )
    return {
        "session_id": "abc123def",
        "transcript_path": str(transcript),
        "last_assistant_message": "I fixed the login page. Tests pass.",
        **extra,
    }


def changed(*names: str) -> Callable[[Path], list[Path]]:
    return lambda project: [project / n for n in names]


def titles(ws: Workspace, collection: str) -> list[str]:
    return [i.title for i in ws.list_items(collection)]


def test_changed_files_with_nothing_recorded_become_a_done_todo_and_a_changelog_row(
    ws: Workspace, project: Path
) -> None:
    result = record_stop(ws, project, event(project), changed=changed("app.py"))
    assert result is not None
    assert titles(ws, "todos") == ["Fix the login page"]
    todo = ws.list_items("todos")[0]
    assert todo.state == "done" and "app.py" in todo.description
    row = ws.list_items("changelog")[0]
    assert row.title == "Fix the login page" and row.fields["todo"] == todo.id


def test_nothing_changed_records_nothing(ws: Workspace, project: Path) -> None:
    assert record_stop(ws, project, event(project), changed=changed()) is None
    assert ws.list_items("todos") == []


def test_work_the_agent_already_recorded_is_not_recorded_twice(
    ws: Workspace, project: Path
) -> None:
    os.utime(project / "app.py", (1_000, 1_000))  # the file changed long ago ...
    ws.add_item(make_item("mine", collection="todos", title="Mine", fields={}))  # ... then recorded
    assert record_stop(ws, project, event(project), changed=changed("app.py")) is None
    assert titles(ws, "todos") == ["Mine"]


def test_one_session_keeps_one_record_that_follows_the_work(ws: Workspace, project: Path) -> None:
    record_stop(ws, project, event(project), changed=changed("app.py"))
    later = event(project, last_assistant_message="I also fixed the logout page.")
    future = (project / "app.py").stat().st_mtime + 10
    os.utime(project / "app.py", (future, future))
    (project / "b.py").write_text("x = 1\n", encoding="utf-8")
    os.utime(project / "b.py", (future, future))
    record_stop(ws, project, later, changed=changed("app.py", "b.py"))
    assert len(ws.list_items("todos")) == 1 and len(ws.list_items("changelog")) == 1
    assert "b.py" in ws.list_items("todos")[0].description


def test_the_title_falls_back_to_the_first_sentence_of_the_last_reply(
    ws: Workspace, project: Path
) -> None:
    result = record_stop(
        ws,
        project,
        {"session_id": "s1", "last_assistant_message": "Added a CLI wrapper. It has tests."},
        changed=changed("app.py"),
    )
    assert result is not None and titles(ws, "todos") == ["Added a CLI wrapper."]


def test_the_title_is_never_a_greeting_or_a_nod(ws: Workspace, project: Path) -> None:
    said = ["hi how are you ?", "resume here", "yes", "Fix the login page", "also the logout page"]
    found = event(project)
    Path(str(found["transcript_path"])).write_text(
        "".join(json.dumps({"type": "user", "message": {"content": text}}) + "\n" for text in said),
        encoding="utf-8",
    )
    record_stop(ws, project, found, changed=changed("app.py"))
    assert titles(ws, "todos") == ["Fix the login page"]


def test_capture_can_be_switched_off_in_the_workspace_and_by_the_environment(
    ws: Workspace, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws.set_capture("off")
    assert record_stop(ws, project, event(project), changed=changed("app.py")) is None
    ws.set_capture("on")
    monkeypatch.setenv("KEEL_CAPTURE", "off")
    assert record_stop(ws, project, event(project), changed=changed("app.py")) is None
    assert ws.list_items("todos") == []


def test_a_workspace_without_todos_is_left_alone_without_an_error(project: Path) -> None:
    bare = Workspace.init(project / ".keel2", "Bare")
    assert record_stop(bare, project, event(project), changed=changed("app.py")) is None


def test_the_command_never_fails_and_prints_nothing(
    ws: Workspace,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(project)
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["record", "--hook"]) == 0
    assert capsys.readouterr().out == ""


def test_the_stop_hook_is_installed_once_beside_the_session_hook() -> None:
    text = apply_session_hook(apply_session_hook(""))
    hooks = json.loads(text)["hooks"]
    assert len(hooks["SessionStart"]) == 1
    commands = [h["command"] for g in hooks["Stop"] for h in g["hooks"]]
    assert commands == [STOP_COMMAND] == ["keel record --hook"]


def test_the_command_records_from_a_real_git_folder(
    ws: Workspace,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    monkeypatch.chdir(project)
    stop = json.dumps({"session_id": "s9", "last_assistant_message": "Fixed the login page."})
    monkeypatch.setattr("sys.stdin", io.StringIO(stop))
    assert main(["record", "--hook"]) == 0
    assert capsys.readouterr().out == ""
    assert titles(ws, "todos") == ["Fixed the login page."]
    assert ws.list_items("todos")[0].state == "done"
