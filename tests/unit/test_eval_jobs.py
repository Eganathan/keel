"""A finished job done again another way: same words, same start, checked by the tests it added."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.unit.test_crew import quiet, says, ws  # noqa: F401

from keel import crew, eval_jobs, evals
from keel.errors import ConflictError, ValidationError
from keel.store import Workspace


def build(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
    (folder / "tests").mkdir(exist_ok=True)
    (folder / "add.py").write_text("def add(a, b):\n    return a + b\n")
    (folder / "tests" / "test_add.py").write_text("from add import add\nassert add(1, 2) == 3\n")
    subprocess.run(["git", "add", "."], cwd=folder, check=True)
    subprocess.run(["git", "commit", "-qm", "add"], cwd=folder, check=True)
    return says("CREW: DONE added it")


def test_a_finished_job_becomes_a_task_with_its_tests_hidden(ws: Workspace) -> None:  # noqa: F811
    assert eval_jobs.jobs(ws) == []
    crew.save_setting(ws.root, "checks", {"alpha": "python3 tests/test_add.py"})
    crew.run_round(ws, crew.Config(), build, quiet)
    assert "one" in {j["id"] for j in eval_jobs.jobs(ws)}
    with pytest.raises(ConflictError, match="allow this project's check"):
        eval_jobs.make(ws, "one")
    crew.allow(ws.root, "checks", "alpha", "python3 tests/test_add.py")
    folder = eval_jobs.make(ws, "one", 1.5)
    assert folder.is_relative_to(ws.root / "local")
    task = evals.load_task(folder)
    document = json.loads((folder / "task.json").read_text())
    assert task.budget == 1.5 and document["at"] == crew.load_state(ws.root)["one"]["base"]
    assert [p.name for p in (folder / "hidden").rglob("*.py")] == ["test_add.py"]
    assert evals._before(task, evals._commit_of(task))  # fails before the work


def test_a_comparison_has_limits(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(crew, "detach", lambda *a, **k: pytest.fail("nothing may start"))
    two = ["plain:sonnet", "quick:sonnet"]
    for ways, times, budget in ((two, 9, 1.0), (two, 1, 50.0), (["plain"], 1, 1.0)):
        with pytest.raises(ValidationError):
            eval_jobs.start(ws, "one", ways, times, budget)
    with pytest.raises(ConflictError, match="only a finished job"):
        eval_jobs.start(ws, "one", two, 1, 1.0)


@pytest.mark.parametrize(
    ("path", "is_test"),
    [
        ("tests/unit/test_a.py", True),
        ("src/a.test.ts", True),
        ("shared/src/commonTest/kotlin/HomeTest.kt", True),
        ("pkg/a_test.go", True),
        ("src/latest.py", False),
        ("src/contest/a.py", False),
    ],
)
def test_what_counts_as_a_test(path: str, is_test: bool) -> None:
    assert bool(eval_jobs.TEST.search(path)) == is_test
