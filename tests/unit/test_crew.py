"""The crew: a fake agent stands in for `claude -p`, everything else (the workspace, git, the guard) is real."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401

from keel import crew, guard
from keel.cli import main
from keel.errors import ValidationError
from keel.store import Workspace

COMMAND = [sys.executable, "-m", "keel"]


@pytest.fixture
def ws(tmp_path: Path, git_identity: None) -> Workspace:  # noqa: F811
    root = tmp_path / "hub"
    root.mkdir()
    assert main(["init", str(root / ".keel"), "--preset", "tracker"]) == 0
    for project in ("alpha", "beta"):
        repo = make_repo(root / project)
        guard.install(repo, root / ".keel", COMMAND)
        assert main(["add", "projects", project, "--title", project, "-w", str(root),
                     "--description", "x", "--path", project]) == 0  # fmt: skip
    for task, project in (("one", "alpha"), ("two", "alpha"), ("three", "beta")):
        assert main(["add", "todos", task, "--title", task, "-w", str(root),
                     "--description", f"do {task}", "--field", f"project={project}"]) == 0  # fmt: skip
        assert main(["crew", "add", task, "-w", str(root)]) == 0
    return Workspace.open(root / ".keel")


def says(text: str, cost: float = 0.5) -> str:
    return json.dumps({"result": text, "session_id": "s-1", "total_cost_usd": cost})


class Agent:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, list[str]]] = []

    def __call__(self, line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        self.calls.append((folder.name, line))
        return self.answers[0] if len(self.answers) == 1 else self.answers.pop(0)


def quiet(task: str, text: str) -> None:
    pass


def status(ws: Workspace, task: str) -> str:
    return str(crew.load_state(ws.root)[task]["status"])


def test_one_task_per_project_runs_and_goes_to_testing(ws: Workspace) -> None:
    agent = Agent(says("Did it.\nCREW: DONE changed a file, tests pass"))
    assert crew.run_round(ws, crew.Config(), agent, quiet) == {"one": "done", "three": "done"}
    assert sorted(folder for folder, _ in agent.calls) == ["alpha", "beta"]
    item = ws.get_item("todos", "one")
    assert item.state == "testing" and "tests pass" in str(item.fields["notes"])
    assert crew.run_round(ws, crew.Config(), agent, quiet) == {"two": "done"}


def test_a_question_is_told_and_the_answer_resumes_the_same_session(ws: Workspace) -> None:
    told: list[tuple[str, str]] = []
    agent = Agent(says("CREW: QUESTION which colour? I recommend blue"))
    crew.run_round(ws, crew.Config(), agent, lambda t, m: told.append((t, m)))
    assert {t for t, _ in told} == {"one", "three"} and "which colour" in told[0][1]
    assert status(ws, "one") == "waiting"
    assert crew.answer(ws, "one", "blue") and not crew.answer(ws, "one", "again")
    agent = Agent(says("CREW: DONE painted it blue"))
    assert crew.run_round(ws, crew.Config(), agent, quiet) == {"one": "done"}
    line = agent.calls[0][1]
    assert line[-2:] == ["--resume", "s-1"] and "The owner answered: blue" in line[2]
    later = crew.prompt(ws, ws.get_item("todos", "two"), {})
    assert "which colour" in later and "blue" in later


def test_the_owner_is_asked_after_three_failures_not_before(ws: Workspace) -> None:
    told: list[str] = []
    agent = Agent(says("I am stuck"))
    for expected in ("retry", "retry", "waiting"):
        assert (
            crew.run_round(ws, crew.Config(), agent, lambda t, m: told.append(t))["one"] == expected
        )
        assert len(told) == (2 if expected == "waiting" else 0)


def test_a_spent_budget_is_asked_about(ws: Workspace) -> None:
    agent = Agent(says("CREW: FAILED not yet", cost=2.0))
    assert crew.run_round(ws, crew.Config(budget_usd=1), agent, quiet)["one"] == "waiting"
    assert "--max-budget-usd" in agent.calls[0][1]


def test_done_with_uncommitted_work_is_not_done(ws: Workspace) -> None:
    def careless(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        (folder / "left.txt").write_text("x")
        return says("CREW: DONE all good")

    assert crew.run_round(ws, crew.Config(), careless, quiet)["one"] == "retry"
    assert ws.get_item("todos", "one").state == "in-progress"


def test_a_task_that_cannot_run_safely_is_held_with_the_reason(ws: Workspace) -> None:
    hub = ws.root.parent
    (hub / "alpha" / "mine.txt").write_text("the owner's half-done work")
    guard.uninstall(hub / "beta")
    chosen, held = crew.pick(ws, 3)
    assert chosen == []
    assert "uncommitted" in held["one"] and "guard is not installed" in held["three"]


def test_a_timeout_or_an_unreadable_answer_is_a_failure(tmp_path: Path) -> None:
    def slow(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        raise subprocess.TimeoutExpired("claude", seconds)

    assert crew.turn(crew.Config(), [], tmp_path, slow).kind == "failed"
    assert crew.read_outcome("not json").kind == "failed"
    assert crew.read_outcome(says("**CREW: DONE** x")).kind == "done"


def test_the_agent_gets_the_guard_and_cannot_be_given_typos_in_settings(tmp_path: Path) -> None:
    line = crew.command(crew.Config(), "p", "", 0)
    assert "keel guard claude-hook" in line[line.index("--settings") + 1]
    assert "--max-budget-usd" not in line and "git push" not in " ".join(line)
    path = crew.config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text('{"max_paralel": 2}')
    with pytest.raises(ValidationError) as said:  # in words, on the page too, not as a bare crash
        crew.load_config(tmp_path)
    assert "max_paralel" in str(said.value) and "restart `keel ui`" in str(said.value)
    path.write_text("{ not json")
    with pytest.raises(ValidationError, match="not valid JSON"):
        crew.load_config(tmp_path)


def test_status_and_answer_from_the_command_line(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    root = str(ws.root.parent)
    assert main(["crew", "status", "-w", root]) == 0
    assert "ready    one" in capsys.readouterr().out
    assert main(["crew", "answer", "one", "x", "-w", root]) == 1


def test_a_task_sent_back_from_testing_runs_again_and_a_claimed_one_is_left(ws: Workspace) -> None:
    agent = Agent(says("CREW: DONE x"))
    crew.run_round(ws, crew.Config(), agent, quiet)
    assert main(["move", "todos", "one", "in-progress", "--through", "-w", str(ws.root)]) == 0
    assert main(["claim", "todos", "three", "-w", str(ws.root)]) == 0
    assert [i.id for i in crew.pick(ws, 3)[0]] == ["one"]
    results = crew.run_round(ws, crew.Config(), agent, quiet)
    assert results == {"one": "done"}


def test_ask_queues_a_job_for_one_project(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    where = ["-w", str(ws.root.parent)]
    for _ in range(2):
        assert main(["ask", "@beta", "Add", "an", "export", "button", *where]) == 0
    item = Workspace.open(ws.root).get_item(crew.TODOS, "beta-add-an-export-button")
    assert item.fields["project"] == "beta" and crew.TAG in item.tags
    assert Workspace.open(ws.root).get_item(crew.TODOS, "beta-add-an-export-button-2")
    assert main(["ask", "@nowhere", "x", *where]) != 0
    assert "queued for the crew" in capsys.readouterr().out


def test_a_turn_stopped_for_time_keeps_its_session_and_tokens(tmp_path: Path) -> None:
    printed = "\n".join(
        json.dumps(x)
        for x in (
            {"type": "system", "session_id": "s1"},
            {"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": 5, "output_tokens": 1}}},
            {"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": 5, "output_tokens": 9}}},
            {"type": "assistant", "message": {"id": "b", "usage": {"cache_read_input_tokens": 7}}},
        )
    )  # fmt: skip

    def late(*_a: object, **_k: object) -> str:
        raise subprocess.TimeoutExpired(["claude"], 1, output=printed + "\n{broken")

    got = crew.turn(crew.Config(), ["claude"], tmp_path, late)
    assert (got.kind, got.session, got.tokens_in, got.tokens_out) == ("failed", "s1", 12, 9)


def test_a_refused_command_is_asked_about_not_tried_again() -> None:
    raw = json.loads(says("I could not test it.\nCREW: FAILED not tested", 1.0))
    raw["permission_denials"] = [
        {"tool_name": "Bash", "tool_input": {"command": "./gradlew desktopTest"}}
    ]
    got = crew.read_outcome(json.dumps(raw))
    assert (
        got.kind == "question" and "./gradlew desktopTest" in got.text and "not tested" in got.text
    )


def test_a_broken_connection_is_not_the_works_fault() -> None:
    got = crew.read_outcome(
        says("API Error: Couldn't connect through your proxy (ERR_PROXY_TUNNEL)", 1.0)
    )
    assert got.kind == "limited" and got.cost == 1.0 and got.resume_at > 0
    assert crew.read_outcome(says("API Error: 400 bad request")).kind == "failed"
