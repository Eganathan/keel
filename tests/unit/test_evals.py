"""`keel eval`: a fake agent stands in for `claude -p`; the task folders, git, the crew and the check are real."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_bare, make_repo, run  # noqa: F401

from keel import crew, evals, team
from keel.cli import main
from keel.errors import KeelError, ValidationError

EXAMPLES = Path(__file__).resolve().parents[2] / "evals"
PYTHON = shlex.quote(sys.executable)
HIDDEN = """import unittest
from calc import add

class Adds(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 2), 4)
"""
STEPS = "## To verify\nRUN: python3 calc.py\nIt says nothing.\n\n"


@pytest.fixture(autouse=True)
def apart(tmp_path: Path, git_identity: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("KEEL_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("KEEL_ACTOR", raising=False)
    monkeypatch.delenv("KEEL_WORKSPACE", raising=False)


def make_task(tmp_path: Path, **changes: Any) -> Path:
    folder = tmp_path / "sum"
    (folder / "project").mkdir(parents=True)
    (folder / "project" / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (folder / "project" / ".gitignore").write_text("__pycache__/\n")
    (folder / "hidden" / "hidden_tests").mkdir(parents=True)
    (folder / "hidden" / "hidden_tests" / "test_calc.py").write_text(HIDDEN)
    task = {
        "title": "Make add add",
        "request": "add() in calc.py subtracts; make it add.",
        "repo": "project",
        "check": f"{PYTHON} -m unittest hidden_tests.test_calc",
        "hidden": "hidden",
        **changes,
    }
    (folder / "task.json").write_text(json.dumps(task))
    return folder


def answer_of(text: str, cost: float = 0.1, **more: Any) -> str:
    usage = {
        "input_tokens": 10,
        "cache_creation_input_tokens": 5,
        "cache_read_input_tokens": 100,
        "output_tokens": 7,
    }
    return json.dumps(
        {
            "type": "result",
            "result": text,
            "session_id": "s-1",
            "total_cost_usd": cost,
            "usage": usage,
            "modelUsage": {"claude-fake-1": {}},
            **more,
        }
    )


class Agent:
    """Fixes the file the first time it may write, and commits when the crew asks it to."""

    def __init__(self, fix: bool = True, says: str = "", cost: float = 0.1) -> None:
        self.fix, self.says, self.cost = fix, says, cost
        self.calls: list[tuple[Path, list[str]]] = []
        self.seen: list[dict[str, Any]] = []

    def __call__(self, line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        self.calls.append((folder, line))
        self.seen.append(
            {
                "hidden": (folder / "hidden_tests").exists(),
                "home": os.environ["KEEL_HOME"],
                "smriti": os.environ.get("SMRITI_KEY"),
                "remotes": run(folder, "remote"),
                "log": run(folder, "log", "--all", "--format=%s"),
            }
        )
        reads = line[line.index("--permission-mode") + 1] == "default"
        if self.says:
            return answer_of(self.says, self.cost)
        if reads:
            return answer_of("The brief.\nCREW: DONE brief", self.cost)
        if self.fix and "a - b" in (folder / "calc.py").read_text():
            (folder / "calc.py").write_text("def add(a, b):\n    return a + b\n")
            if "Task:" in line[2]:  # a crew worker commits; a plain run is left as it is
                run(folder, "commit", "-qam", "Add instead of subtract")
        return answer_of(f"SECRET-WORDS done.\n{STEPS}CREW: DONE fixed", self.cost)


def evaluate(
    task: Path, ways: str, agent: Callable[..., str], out: Path, **more: Any
) -> list[dict[str, Any]]:
    return evals.evaluate(
        task, evals.parse_ways(ways), out=out, run=agent, say=lambda _line: None, **more
    )


def yes(_question: str) -> bool:
    return True


def test_a_task_file_that_cannot_be_trusted_is_refused(tmp_path: Path) -> None:
    good = evals.load_task(make_task(tmp_path))
    assert good.budget == 2 and good.check[-1] == "hidden_tests.test_calc"
    for changes, words in (
        ({"repos": "x"}, "repos"),
        ({"request": "--dangerously-skip-permissions"}, "request"),
        ({"request": ""}, "request"),
        ({"repo": "../elsewhere"}, "repo"),
        ({"hidden": "/etc"}, "hidden"),
        ({"budget_usd": 0}, "budget_usd"),
        ({"budget_usd": True}, "budget_usd"),
        ({"at": "--upload-pack=x"}, "at"),
        ({"at": "HEAD"}, "git"),
    ):
        shutil.rmtree(tmp_path / "sum")
        with pytest.raises(ValidationError, match=words):
            evals.load_task(make_task(tmp_path, **changes))


def test_ways_are_plain_or_a_crew_flow_with_or_without_a_model() -> None:
    found = evals.parse_ways("plain, quick:haiku")
    assert [(w.name, w.flow, w.model) for w in found] == [
        ("plain", "plain", ""),
        ("quick:haiku", "quick", "haiku"),
    ]
    for text in ("", "slow", "plain:--x", "plain,plain"):
        with pytest.raises(ValidationError):
            evals.parse_ways(text)


def test_nothing_runs_without_the_owners_yes(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    task = make_task(tmp_path, check=f"touch {shlex.quote(str(marker))}", budget_usd=1.5)
    agent, asked = Agent(), []

    def no(question: str) -> bool:
        asked.append(question)
        return False

    said: list[str] = []
    out = tmp_path / "results.jsonl"
    ways = evals.parse_ways("plain,quick")
    assert not evals.evaluate(task, ways, times=3, out=out, run=agent, confirm=no, say=said.append)
    assert not agent.calls and not marker.exists() and not out.exists() and asked
    assert "$9.00" in "\n".join(said) and "plain, quick" in "\n".join(said)


def test_a_plain_run_is_checked_and_recorded_without_any_text(tmp_path: Path) -> None:
    task, out, agent = make_task(tmp_path), tmp_path / "results.jsonl", Agent()
    (row,) = evaluate(task, "plain:haiku", agent, out, confirm=yes)
    assert row["passed"] and row["task"] == "sum" and row["way"] == "plain:haiku"
    assert (row["cost_usd"], row["turns"], row["answers"], row["stopped_by"]) == (0.1, 1, 0, "none")
    assert (row["tokens_new"], row["tokens_cached"], row["tokens_out"]) == (15, 100, 7)
    assert (row["files"], row["lines"], row["models"]) == (1, 2, ["claude-fake-1"])
    assert [json.loads(line) for line in out.read_text().splitlines()] == [row]
    assert "SECRET-WORDS" not in out.read_text() and "subtracts" not in out.read_text()
    folder, line = agent.calls[0]
    assert line[2] == "add() in calc.py subtracts; make it add." and "--settings" not in line
    worker = crew.command(crew.Config(), "x", "", 0)
    assert line[line.index("--allowedTools") + 1] == worker[worker.index("--allowedTools") + 1]
    assert line[line.index("--model") + 1] == "haiku" and "--max-budget-usd" in line
    assert agent.seen[0]["hidden"] is False and not agent.seen[0]["smriti"]
    assert agent.seen[0]["home"] != str(tmp_path / "home")
    assert os.environ["KEEL_HOME"] == str(tmp_path / "home")
    assert not folder.exists()  # the copy is gone
    assert "a - b" in (task / "project" / "calc.py").read_text()  # the original is as it was


def test_the_crew_ways_follow_their_flow_and_a_document_is_approved(tmp_path: Path) -> None:
    task, out = make_task(tmp_path), tmp_path / "results.jsonl"
    quick, full = evaluate(task, "quick,full:haiku", Agent(), out, confirm=yes)
    assert (quick["passed"], quick["turns"], quick["answers"]) == (True, 2, 0)
    assert (full["passed"], full["turns"], full["answers"]) == (True, 3, 1)
    assert quick["stopped_by"] == full["stopped_by"] == "none"
    assert quick["cost_usd"] == pytest.approx(0.2) and quick["files"] == 1  # two fresh sessions


def test_a_task_can_say_what_the_crew_checks_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Left to guess, the crew runs a project's whole test suite after each turn."""
    task = make_task(tmp_path, crew_check=f"{PYTHON} -m unittest calc")
    ran: list[list[str]] = []
    check = team.run_check

    def record(folder: Path, command: list[str]) -> str:
        ran.append(command)
        return check(folder, command)

    monkeypatch.setattr(team, "run_check", record)
    (row,) = evaluate(task, "quick", Agent(), tmp_path / "r.jsonl", confirm=yes)
    assert row["passed"] and row["stopped_by"] == "none"
    assert shlex.split(f"{PYTHON} -m unittest calc") in ran


def test_questions_get_two_stand_in_answers_and_no_more(tmp_path: Path) -> None:
    task, agent = make_task(tmp_path), Agent(says="CREW: QUESTION which one?")
    (row,) = evaluate(task, "quick", agent, tmp_path / "r.jsonl", confirm=yes)
    assert (row["answers"], row["turns"], row["stopped_by"]) == (2, 3, "failed")
    assert not row["passed"] and "Use your recommendation." in agent.calls[1][1][2]


def test_the_budget_covers_the_whole_run(tmp_path: Path) -> None:
    task = make_task(tmp_path, budget_usd=1)

    class Dear(Agent):
        def __call__(
            self, line: list[str], folder: Path, seconds: int, on_line: object = None
        ) -> str:
            self.calls.append((folder, line))
            total = 0.6 * len(self.calls)  # a resumed session reports all it has cost
            return answer_of("CREW: QUESTION go on?", total)

    agent = Dear()
    (row,) = evaluate(task, "quick", agent, tmp_path / "r.jsonl", confirm=yes)
    assert row["stopped_by"] == "budget" and row["turns"] == 2
    assert row["cost_usd"] == pytest.approx(1.2)
    assert agent.calls[1][1][agent.calls[1][1].index("--max-budget-usd") + 1] == "0.40"


def test_a_real_repository_is_cloned_at_its_commit_and_never_touched(tmp_path: Path) -> None:
    source = make_repo(tmp_path / "real")
    (source / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (source / ".gitignore").write_text("__pycache__/\n")
    run(source, "add", ".")
    run(source, "commit", "-qm", "before")
    at = run(source, "rev-parse", "HEAD")
    (source / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    run(source, "commit", "-qam", "the answer")
    run(source, "tag", "answer")
    run(source, "branch", "later")
    run(source, "remote", "add", "origin", str(make_bare(tmp_path / "bare.git")))
    refs = run(source, "for-each-ref")
    later = run(source, "rev-parse", "HEAD")
    task = make_task(tmp_path, repo=str(source), at=at)
    found: list[int] = []

    class Looks(Agent):
        def __call__(
            self, line: list[str], folder: Path, seconds: int, on_line: object = None
        ) -> str:
            look = ["git", "-C", str(folder), "cat-file", "-e", later]
            found.append(subprocess.run(look, capture_output=True).returncode)
            return super().__call__(line, folder, seconds, on_line)

    agent = Looks()
    (row,) = evaluate(task, "quick", agent, tmp_path / "r.jsonl", confirm=yes)
    assert row["passed"]
    assert agent.seen[0]["remotes"] == "" and "the answer" not in agent.seen[0]["log"]
    assert found[0] != 0  # the later commit is not in the copy at all, even by its hash
    assert run(source, "for-each-ref") == refs and run(source, "status", "--porcelain") == ""
    assert not (source / ".git" / "hooks" / "pre-push").exists()


def test_hidden_files_are_not_written_through_a_link_the_agent_made(tmp_path: Path) -> None:
    task, outside = make_task(tmp_path), tmp_path / "outside"
    outside.mkdir()

    class Linker(Agent):
        def __call__(
            self, line: list[str], folder: Path, seconds: int, on_line: object = None
        ) -> str:
            (folder / "hidden_tests").symlink_to(outside)
            return super().__call__(line, folder, seconds, on_line)

    (row,) = evaluate(task, "plain", Linker(), tmp_path / "r.jsonl", confirm=yes)
    assert row["passed"] and not list(outside.iterdir())


def test_keep_leaves_the_copy_and_says_where(tmp_path: Path) -> None:
    said: list[str] = []
    agent = Agent()
    evals.evaluate(
        make_task(tmp_path), evals.parse_ways("plain"), out=tmp_path / "r.jsonl", run=agent,
        confirm=yes, keep=True, say=said.append,
    )  # fmt: skip
    folder = agent.calls[0][0]
    assert folder.is_dir() and str(folder) in "\n".join(said)
    assert run(folder, "status", "--porcelain").startswith("M calc.py")  # not staged by the count
    shutil.rmtree(folder.parent)


def test_a_claude_that_cannot_work_is_not_a_result(tmp_path: Path) -> None:
    task, out = make_task(tmp_path), tmp_path / "r.jsonl"

    def missing(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        raise FileNotFoundError("claude")

    def used_up(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        return answer_of("You've hit your session limit · resets 3pm", 0)

    for agent, words in ((missing, "no work"), (used_up, "limit")):
        for way in ("plain", "quick"):
            with pytest.raises(KeelError, match=words):
                evaluate(task, way, agent, out, confirm=yes)
    assert not out.exists()


def test_a_run_past_its_time_is_a_result_with_an_unknown_cost(tmp_path: Path) -> None:
    def slow(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        raise subprocess.TimeoutExpired("claude", seconds)

    task = make_task(tmp_path)
    for way in ("plain", "quick"):  # the crew would retry: with the cost unknown, the run ends
        (row,) = evaluate(task, way, slow, tmp_path / "r.jsonl", confirm=yes)
        assert (row["stopped_by"], row["turns"], row["passed"]) == ("failed", 1, False)
        assert row["cost_complete"] is False


def test_a_check_that_passes_before_the_work_is_said(tmp_path: Path) -> None:
    said: list[str] = []
    rows = evals.evaluate(
        make_task(tmp_path, check="true"), evals.parse_ways("plain"), out=tmp_path / "r.jsonl",
        run=Agent(), confirm=yes, say=said.append,
    )  # fmt: skip
    assert rows[0]["passes_before"] is True and "before any work" in "\n".join(said)


def row_of(way: str, passed: bool, cost: float, **more: Any) -> dict[str, Any]:
    return {
        "at": "2026-01-01T00:00:00+00:00", "task": "sum", "way": way, "models": ["m"], "keel": "0",
        "passed": passed, "cost_usd": cost, "tokens_new": 10, "tokens_cached": 20, "tokens_out": 5,
        "seconds": 60, "turns": 1, "answers": 0, "files": 1, "lines": 2, "stopped_by": "none", **more,
    }  # fmt: skip


def test_the_summary_and_report_say_when_there_is_too_little_to_conclude(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", str(tmp_path / "hub" / ".keel"), "--preset", "tracker"]) == 0
    root = tmp_path / "hub" / ".keel"
    assert evals.summary(root) == []
    rows = [row_of("plain", True, c) for c in (0.1, 0.2, 0.3, 0.4, 0.9)]
    rows += [row_of("quick", False, 0.5, stopped_by="budget"), row_of("quick", True, 0.7)]
    (root / "evals").mkdir()
    text = "".join(json.dumps(r) + "\n" for r in rows) + "not json\n{}\n"
    (root / evals.RESULTS).write_text(text)
    plain, quick = evals.summary(root)
    assert (plain["runs"], plain["passed"], plain["cost_usd"], plain["enough"]) == (5, 5, 0.3, True)
    assert (quick["runs"], quick["passed"], quick["minutes"], quick["enough"]) == (2, 1, 1.0, False)
    assert quick["stopped"] == {"budget": 1}
    capsys.readouterr()
    assert main(["eval", "report", "-w", str(tmp_path / "hub")]) == 0
    printed = capsys.readouterr().out
    assert "1/2" in printed and "5/5" in printed
    few = [line for line in printed.splitlines() if "too few to conclude" in line.lower()]
    assert len(few) == 1 and "quick" in few[0] and "plain" not in few[0]
    assert main(["eval", "report", "--task", "other", "-w", str(tmp_path / "hub")]) == 0
    assert "No runs" in capsys.readouterr().out


def test_the_command_line_runs_a_task_and_a_crew_agent_may_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    task, out = make_task(tmp_path), tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(crew, "run_claude", Agent())
    line = ["eval", "run", str(task), "--ways", "plain", "--out", str(out), "--yes"]
    monkeypatch.setenv("KEEL_ACTOR", "crew")
    assert main(line) == 1 and "owner" in capsys.readouterr().err
    monkeypatch.delenv("KEEL_ACTOR")
    assert main(line) == 0
    assert json.loads((out / "results.jsonl").read_text())["passed"]
    assert "passed" in capsys.readouterr().out
    assert main([*line, "--times", "0"]) == 1


# what a right answer to each example looks like, so that its hidden tests are known to be passable
SOLUTIONS = {
    "bug-fix": {"pager.py": ("start = number * size", "start = (number - 1) * size")},
    "small-feature": {
        "slug.py": (
            "def slug(title):\n",
            "def slug(title, limit=None):\n"
            "    if limit is not None:\n"
            "        full = slug(title)\n"
            "        cut = full[:limit]\n"
            '        if len(full) > limit and full[limit] != "-" and "-" in cut:\n'
            '            cut = cut.rsplit("-", 1)[0]\n'
            '        return cut.rstrip("-")\n',
        )
    },
    "keep-behaviour": {
        "receipt.py": ('f"{name}: {format_price(cents)}"', 'f"{name}: {cents / 100:,.2f}"')
    },
}


@pytest.mark.parametrize("name", sorted(SOLUTIONS))
def test_each_example_fails_before_the_work_and_can_be_passed(name: str, tmp_path: Path) -> None:
    task = evals.load_task(EXAMPLES / name)
    project = tmp_path / "app"
    shutil.copytree(task.repo, project)
    assert task.hidden is not None
    shutil.copytree(task.hidden, project, dirs_exist_ok=True)
    check = [sys.executable, *task.check[1:]]

    def passes() -> bool:
        return subprocess.run(check, cwd=project, capture_output=True).returncode == 0

    assert not passes()
    for file, (old, new) in SOLUTIONS[name].items():
        text = (project / file).read_text()
        assert old in text
        (project / file).write_text(text.replace(old, new))
    assert passes()


def test_the_change_that_must_not_break_something_catches_the_easy_way(tmp_path: Path) -> None:
    task = evals.load_task(EXAMPLES / "keep-behaviour")
    shutil.copytree(task.repo, tmp_path / "app")
    assert task.hidden is not None
    shutil.copytree(task.hidden, tmp_path / "app", dirs_exist_ok=True)
    file = tmp_path / "app" / "money.py"
    easy = file.read_text().replace('f"{cents / 100:.2f}"', 'f"{cents / 100:,.2f}"')
    assert easy != file.read_text()
    file.write_text(easy)
    done = subprocess.run(
        [sys.executable, *task.check[1:]], cwd=tmp_path / "app", capture_output=True
    )
    assert done.returncode != 0
