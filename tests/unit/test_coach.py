"""The prompt coach: code marks the rubric, a fake model rewrites, and nothing is ever sent by the coach."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401

from keel import coach, crew, crew_cli, skills
from keel.cli import main
from keel.errors import ConflictError, ValidationError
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


DONE = "Done when: the clock shows seconds\nCheck: uv run pytest"
GOOD = [
    f"Goal: show seconds on the clock\nFiles: src/clock.py\n{DONE}",
    f"Show seconds on the clock.\nIt is in src/clock.py today.\n{DONE}",
    f"Show seconds on the clock\nFiles: any\n{DONE}",
    "Show seconds on the clock\nFiles: src/\nDone when:\n- seconds are shown\n- tests pass\n"
    "Check: uv run pytest",
    "@backlog:tidy-clock\nFiles: src/clock.py\nCheck: uv run pytest",
    f"**Goal:** show seconds on the clock\n- Files: `src/clock.py`, tests/test_clock.py\n{DONE}",
]
REQUEST = (
    "in our previous conversations i noticed the prompt is the problem thats getting more evident with the "
    "system, should we have a cheap model to assens and help me imprive the prompt so i can effectively make "
    "the rest of the implementation quicker, this also improved my prompting skills and will reduce tokens"
)
BAD = [
    (REQUEST, {"goal", "files", "done", "check"}),
    ("fix it", {"goal", "files", "done", "check"}),
    ("Add a clock to the header", {"files", "done", "check"}),
    ("Goal: add a clock\nFiles: src/clock.py\nCheck: uv run pytest", {"done"}),
    ("Goal: ?\nFiles: any\nDone when: it works\nCheck: make test", {"goal"}),
    ("Make the clock show seconds.\nFiles: src/clock.py\nDone when: ?", {"done", "check"}),
]


def marked(ws: Workspace, text: str, flow: str = "full") -> dict[str, dict[str, Any]]:
    return {i["name"]: i for i in coach.score(text, coach.facts(ws, "app", text, flow))}


def missing(items: dict[str, dict[str, Any]]) -> set[str]:
    return {name for name, item in items.items() if item["state"] == "missing"}


def rewrites(text: str) -> Any:
    """A model that answers `text`; what it was asked is kept."""
    asked: list[list[str]] = []

    def model(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        asked.append(line)
        assert seconds == 60 and not list(folder.iterdir())
        return json.dumps({"result": text})

    model.asked = asked  # type: ignore[attr-defined]
    return model


def test_good_prompts_have_no_gaps(ws: Workspace) -> None:
    for text in GOOD:
        assert missing(marked(ws, text)) == set(), text


def test_bad_prompts_name_their_gaps(ws: Workspace) -> None:
    for text, gaps in BAD:
        assert missing(marked(ws, text)) == gaps, text


def test_each_item_says_who_gave_it(ws: Workspace) -> None:
    items = marked(ws, "Add a clock to the header")
    assert items["goal"]["state"] == "said"
    for name in ("project", "budget", "date", "mustnot"):
        assert items[name]["state"] == "filled", name
    assert "no pushes" in items["mustnot"]["value"]
    # a question changes nothing, so it is not asked for files, a check or what must not happen
    assert set(marked(ws, "What does the clock do?", "research")) == {
        "goal",
        "project",
        "done",
        "budget",
        "date",
    }


def test_a_path_that_is_not_in_the_project_is_marked(ws: Workspace) -> None:
    files = marked(ws, "Goal: add a clock\nFiles: src/clock.py, src/nope.py")["files"]
    assert files["state"] == "said" and files["unknown"] == ["src/nope.py"]


def test_the_rewrite_keeps_tags_and_never_invents(ws: Workspace) -> None:
    skills.write(ws.root, "tidy", "be tidy", "skill")
    model = rewrites(
        "Goal: add a clock\nFiles: src/clock.py\nCheck: rm -rf /\nBudget: $99\n"
        "Reasons:\n- named the goal\n- named the file"
    )
    got = coach.review(ws, "app", "add a clock @skill:tidy", "full", run=model)
    assert "@skill:tidy" in got["rewrite"] and "Done when: ?" in got["rewrite"]
    assert "rm -rf" not in got["rewrite"] and "$99" not in got["rewrite"]
    assert got["reasons"] == ["named the goal", "named the file"] and not got["error"]
    assert {i["name"] for i in got["items"] if i["state"] == "missing"} == {"done", "check"}
    line = model.asked[0]
    assert line[line.index("--model") + 1] == "haiku" and line[line.index("--tools") + 1] == ""
    assert "src/clock.py" in line[line.index("-p") + 1]  # it is given the project's files


def test_a_complete_prompt_costs_no_model_call(ws: Workspace) -> None:
    model = rewrites("never")
    got = coach.review(ws, "app", GOOD[0], "full", run=model)
    assert not model.asked and got["rewrite"].startswith(GOOD[0]) and "Must not:" in got["rewrite"]


def test_a_coach_that_fails_leaves_the_draft_and_the_score(ws: Workspace) -> None:
    def slow(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        raise subprocess.TimeoutExpired("claude", seconds)

    got = coach.review(ws, "app", "add a clock", "full", run=slow)
    assert got["rewrite"] == "add a clock" and "60 seconds" in got["error"]
    assert any(i["state"] == "missing" for i in got["items"])


def test_a_review_is_used_once_and_edits_are_shown_to_the_coach(ws: Workspace) -> None:
    model = rewrites("Goal: add a clock")
    got = coach.review(ws, "app", "add a clock", "full", run=model)
    sent = coach.take(ws, got["id"], "app", "Goal: put a clock in the header\nDone when: ?")
    assert sent == "Goal: put a clock in the header"  # a line left at ? says nothing
    coach.sent(ws, got["id"], "app", "full", sent, "app-clock")
    with pytest.raises(ConflictError):
        coach.take(ws, got["id"], "app", "again")
    with pytest.raises(ValidationError):
        coach.take(ws, "nothing", "app", "x")
    coach.review(ws, "app", "add a date", "full", run=model)
    assert "put a clock in the header" in model.asked[-1][model.asked[-1].index("-p") + 1]


def test_terms_and_files_outside_them() -> None:
    terms = coach.terms("Goal: x\nFiles: src/, docs/*.md, a.py\nBudget: $2.50")
    assert terms == {"allowed": ["src/", "docs/*.md", "a.py"], "budget": 2.5}
    changed = ["src/x/y.py", "docs/a.md", "a.py", "b.py"]
    assert coach.outside(changed, terms["allowed"]) == ["b.py"]
    assert coach.outside(changed, coach.terms("Files: any")["allowed"]) == []
    assert coach.terms("add a clock") == {"allowed": [], "budget": None}


def test_a_job_is_titled_by_its_goal_and_has_its_own_budget(ws: Workspace) -> None:
    job = "Goal: add a clock\nFiles: src/clock.py\nBudget: $3"
    task = crew_cli.add_task(ws, "app", job)
    assert task == "app-add-a-clock" and ws.get_item(crew.TODOS, task).title == "add a clock"
    entry = crew.load_state(ws.root)[task]
    assert entry["budget"] == 3 and entry["allowed"] == ["src/clock.py"]


def test_ask_prints_the_gaps_and_still_queues(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["ask", "@app", "add", "a", "clock", "-w", str(ws.root.parent)]) == 0
    out = capsys.readouterr().out
    assert "Not in your prompt: Files, Done when" in out and "queued" in out


def test_the_report_counts_gaps_and_rework_by_month(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    task = crew_cli.add_task(ws, "app", "add a clock")
    coach.sent(ws, "", "app", "full", "add a clock", task, ["files", "done", "check"])
    folder = crew.documents_path(ws.root, task)
    (folder / "turns.jsonl").write_text(json.dumps({"outcome": "back", "cost": 0.5}) + "\n")
    app = ws.root.parent / "app"
    crew.remember(
        ws.root, task, followups=1, total_cost=0.5, base=crew._git(app, "rev-parse", "HEAD")
    )
    (app / "src/clock.py").write_text("x = 2\n")
    run(app, "commit", "-qam", "clock")
    crew.remember(ws.root, task, last_commit=crew._git(app, "rev-parse", "HEAD"))
    run(app, "revert", "--no-edit", "HEAD")
    row = coach.report(ws)[-1]
    assert (row["prompts"], row["missing"], row["jobs"]) == (1, 3.0, 1)
    assert (row["sendbacks"], row["followups"], row["reverts"], row["cost"]) == (1, 1, 1, 0.5)
    assert main(["crew", "prompts", "-w", str(ws.root.parent)]) == 0
    assert row["month"] in capsys.readouterr().out


def test_a_lazy_job_from_the_backlog_is_not_counted_as_saying_nothing(ws: Workspace) -> None:
    assert coach.gaps(ws, "app", "@backlog:tidy-clock", "full") == ["files", "check"]


def test_what_the_owner_said_is_never_lost_in_the_rewrite(ws: Workspace) -> None:
    model = rewrites("Goal: ?\nDone when: ?")
    got = coach.review(ws, "app", "add a price list page\nFiles: src/clock.py", "full", run=model)
    assert (
        "Goal: add a price list page" in got["rewrite"] and "Files: src/clock.py" in got["rewrite"]
    )
    assert "goal" not in {i["name"] for i in got["items"] if i["state"] == "missing"}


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
    assert coach.terms(f"Goal: x\nBudget: {said}")["budget"] == limit
