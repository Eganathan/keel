"""What a job's own words set: its title, the files it may change and its spending limit."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401

from keel import crew, crew_cli, jobtext
from keel.cli import main
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path, git_identity: None) -> Workspace:  # noqa: F811
    project = tmp_path / "proj"
    project.mkdir()
    Workspace.init(project / ".keel", "Live")
    install_tracker(Workspace.open(project / ".keel"))
    app = make_repo(project / "app")
    for name in ("src/clock.py", "tests/test_clock.py"):
        (app / name).parent.mkdir(exist_ok=True)
        (app / name).write_text("x = 1\n")
    run(app, "add", "-A")
    run(app, "commit", "-qm", "code")
    root = str(project / ".keel")
    assert main(["add", "projects", "app", "--title", "app", "-w", root,
                 "--description", "x", "--path", "app"]) == 0  # fmt: skip
    assert main(["add", "todos", "tidy-clock", "-w", root, "--title", "Show seconds on the clock",
                 "--description", "seconds", "--field", "project=app",
                 "--field", "acceptance=the clock shows seconds"]) == 0  # fmt: skip
    return Workspace.open(project / ".keel")


def test_terms_and_files_outside_them() -> None:
    terms = jobtext.terms("Goal: x\nFiles: src/, docs/*.md, a.py\nBudget: $2.50")
    assert terms == {"allowed": ["src/", "docs/*.md", "a.py"], "budget": 2.5}
    changed = ["src/x/y.py", "docs/a.md", "a.py", "b.py"]
    assert jobtext.outside(changed, terms["allowed"]) == ["b.py"]
    assert jobtext.outside(changed, jobtext.terms("Files: any")["allowed"]) == []
    assert jobtext.terms("add a clock") == {"allowed": [], "budget": None}


def test_a_job_is_titled_by_its_goal_and_has_its_own_budget(ws: Workspace) -> None:
    job = "Goal: add a clock\nFiles: src/clock.py\nBudget: $3"
    task = crew_cli.add_task(ws, "app", job)
    assert task == "app-add-a-clock" and ws.get_item(crew.TODOS, task).title == "add a clock"
    entry = crew.load_state(ws.root)[task]
    assert entry["budget"] == 3 and entry["allowed"] == ["src/clock.py"]


@pytest.mark.parametrize(
    ("said", "limit"),
    [
        ("$1,000", 1000.0),
        ("1,500 USD", 1500.0),
        ("5 dollars", 5.0),
        ("$2 (no more)", 2.0),
        ("$5.", 5.0),
        ("12", 12.0),
        ("30 minutes", None),  # not money: the workspace's budget stays
        ("1.5 hours", None),
        ("10k tokens", None),
        ("$10k", None),
        ("$-1", None),
        ("?", None),
    ],
)
def test_only_an_amount_of_money_is_a_jobs_budget(said: str, limit: float | None) -> None:
    assert jobtext.terms(f"Goal: x\nBudget: {said}")["budget"] == limit


def test_ask_queues_the_job_as_it_was_written(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["ask", "@app", "add", "a", "clock", "-w", str(ws.root.parent)]) == 0
    out = capsys.readouterr().out
    assert "queued" in out and "Not in your prompt" not in out
    assert crew.request(ws.root, "app-add-a-clock").strip() == "add a clock"
