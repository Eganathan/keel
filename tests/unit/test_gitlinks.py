from __future__ import annotations

import datetime
import json
import subprocess
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.briefing import briefing
from keel.briefing_text import render
from keel.doctor import diagnose
from keel.gitlinks import STALE_DAYS, activity, link_problems
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox

T0 = datetime.datetime(2026, 12, 4, 10, 0, tzinfo=datetime.UTC)


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def commit(folder: Path, name: str, message: str) -> None:
    (folder / name).write_text(message)
    git(folder, "add", name)
    git(folder, "commit", "-q", "-m", message)


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Git links")
    install_tracker(workspace)
    git(workspace.root, "init", "-q", "-b", "main")
    commit(workspace.root, "a.txt", "first")
    workspace.add_item(make_item("x", collection="todos", title="Fix login", fields={}))
    box = Toolbox(workspace, client="alice")
    box.clock = lambda: T0
    box.call("start_item", {"collection": "todos", "id": "x"})  # records keel/todos-x
    return workspace


def lines(ws: Workspace) -> str:
    return "\n".join(render(briefing(ws, None, now=T0)))


def test_a_branch_ahead_of_main_is_reported_with_its_commits_and_mentions(ws: Workspace) -> None:
    git(ws.root, "checkout", "-q", "-b", "keel/todos-x")
    commit(ws.root, "b.txt", "x: reproduce the bug")
    commit(ws.root, "c.txt", "unrelated change")
    found = activity(ws.root, "keel/todos-x", "x")
    assert found is not None and found.ahead == 2 and not found.merged and found.mentions == 1
    assert "branch keel/todos-x: 2 commits ahead of main, 1 mentioning x" in lines(ws)


def test_a_branch_that_does_not_exist_yet_says_so_and_no_repository_says_nothing(
    ws: Workspace, tmp_path: Path
) -> None:
    found = activity(ws.root, "keel/todos-x", "x")
    assert found is not None and not found.exists
    assert "branch keel/todos-x: not created yet" in lines(ws)
    assert activity(tmp_path / "nowhere", "keel/todos-x", "x") is None


def test_a_merged_branch_with_an_unfinished_item_is_flagged_everywhere(ws: Workspace) -> None:
    git(ws.root, "checkout", "-q", "-b", "keel/todos-x")
    commit(ws.root, "b.txt", "x: the fix")
    git(ws.root, "checkout", "-q", "main")
    git(ws.root, "merge", "-q", "--no-ff", "keel/todos-x", "-m", "merge x")
    assert "merged into main, but the item is still in in-progress" in lines(ws)
    problems = link_problems(ws, T0)
    assert len(problems) == 1 and "todos/x" in problems[0] and "keel done" in problems[0]
    report = diagnose(ws.root, {})
    assert [f.code for f in report.findings if f.code == "git"] == ["git"] and report.ok
    Toolbox(ws, client="alice").call(
        "finish_item", {"collection": "todos", "id": "x", "force": True}
    )
    assert link_problems(ws, T0) == []  # closed: nothing to say


def test_work_with_no_commits_for_a_long_time_is_flagged(ws: Workspace) -> None:
    path = ws.root / "collections" / "todos" / "items" / "x.json"
    document = json.loads(path.read_text())
    old = (T0 - datetime.timedelta(days=STALE_DAYS + 3)).date().isoformat()
    document["state_since"] = old
    path.write_text(json.dumps(document))
    [problem] = link_problems(ws, T0)
    assert f"{STALE_DAYS + 3} days" in problem and "no commits" in problem
    git(ws.root, "checkout", "-q", "-b", "keel/todos-x")
    commit(ws.root, "b.txt", "x: recent work")
    assert link_problems(ws, T0 + datetime.timedelta(days=0)) == []  # recent commits: not stale


def test_items_without_a_branch_or_a_repository_are_never_flagged(tmp_path: Path) -> None:
    plain = Workspace.init(tmp_path / "plain", "Plain")
    install_tracker(plain)
    plain.add_item(make_item("y", collection="todos", title="Y", fields={}))
    plain.move("todos", "y", "in-progress")
    assert link_problems(plain, T0) == []
