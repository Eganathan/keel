"""The software factory: a crew task moving through roles, with the owner's approval between them. A fake agent
stands in for `claude -p`; the workspace, git and the guard are real."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401
from tests.unit.test_crew import quiet, says, status, ws  # noqa: F401

from keel import crew, crew_log, roles
from keel.store import Workspace


class Agent:
    """Answers each turn in order, and records what it was asked."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.calls: list[list[str]] = []

    def __call__(self, line: list[str], folder: Path, seconds: int, on_line: Any = None) -> str:
        self.calls.append(line)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def flag(line: list[str], name: str) -> str:
    return line[line.index(name) + 1] if name in line else ""


def step(ws: Workspace, agent: Any, task: str = "one", **cfg: Any) -> str | None:  # noqa: F811
    return crew.run_round(ws, crew.Config(**cfg), agent, quiet, project="alpha").get(task)


def entry(ws: Workspace, task: str = "one") -> dict[str, Any]:  # noqa: F811
    return crew.load_state(ws.root)[task]


def document(ws: Workspace, name: str) -> str:  # noqa: F811
    return crew.documents(ws.root, "one").get(name, "")


@pytest.fixture
def full(ws: Workspace) -> Workspace:  # noqa: F811
    crew.remember(ws.root, "one", flow="full")
    return ws


def test_a_full_task_stops_for_approval_twice_then_is_built_tested_and_designed(
    full: Workspace,
) -> None:
    agent = Agent(says("## Design\nthe plan of it\nCREW: DONE design ready"))
    assert step(full, agent) == "approval"
    assert "the plan of it" in document(full, "design.md")
    first = agent.calls[0]
    assert (
        "Edit" in flag(first, "--disallowedTools") and flag(first, "--permission-mode") == "default"
    )
    assert step(full, agent) is None  # nothing moves without the owner

    assert crew.approve(full, "one")
    agent = Agent(says("## Tasks\n1. do it\nCREW: DONE plan ready"))
    assert step(full, agent) == "approval"
    assert "the plan of it" in agent.calls[0][2] and "--resume" not in agent.calls[0]
    assert crew.approve(full, "one") and not crew.approve(full, "one")

    agent = Agent(says("CREW: DONE built"))
    for _ in range(3):  # worker, QA, designer
        assert step(full, agent) == "next"
    assert step(full, agent) == "done"  # QA once more after the designer
    assert [roles.title_of(line[2]) for line in agent.calls] == [
        "Worker", "QA", "Designer", "QA"
    ]  # fmt: skip
    assert "do it" in agent.calls[0][2] and flag(agent.calls[0], "--disallowedTools") == ""
    assert full.get_item("todos", "one").state == "testing"
    assert entry(full)["total_cost"] == pytest.approx(3.0)


def test_a_small_task_goes_straight_to_the_worker_then_qa(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    agent = Agent(says("CREW: DONE fixed"))
    assert step(ws, agent) == "next" and step(ws, agent) == "done"
    assert [roles.title_of(line[2]) for line in agent.calls] == ["Worker", "QA"]


def test_a_comment_on_a_document_resumes_the_session_that_wrote_it(full: Workspace) -> None:
    step(full, Agent(says("v1\nCREW: DONE ready")))
    assert crew.answer(full, "one", "make it smaller")
    agent = Agent(says("v2\nCREW: DONE smaller"))
    assert step(full, agent) == "approval"
    assert "The owner says: make it smaller" in agent.calls[0][2]
    assert flag(agent.calls[0], "--resume") == "s-1" and "v2" in document(full, "design.md")


def test_a_follow_up_on_finished_work_goes_back_to_the_worker(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    agent = Agent(says("CREW: DONE fixed"))
    step(ws, agent), step(ws, agent)
    assert crew.answer(ws, "one", "also the title")
    assert ws.get_item("todos", "one").state == "in-progress"
    agent = Agent(says("CREW: DONE title too"))
    assert step(ws, agent) == "next"
    assert roles.title_of(agent.calls[0][2]) == "Worker" or "also the title" in agent.calls[0][2]
    assert flag(agent.calls[0], "--resume") == "s-1"


def test_a_planner_that_gives_no_document_has_failed(full: Workspace) -> None:
    assert step(full, Agent(says("CREW: DONE all good"))) == "retry"
    assert document(full, "design.md") == ""


def test_a_planner_that_changed_files_has_failed(full: Workspace) -> None:
    def meddle(line: list[str], folder: Path, seconds: int, on_line: Any = None) -> str:
        (folder / "new.txt").write_text("x")
        return says("doc\nCREW: DONE ready")

    assert crew.run_round(full, crew.Config(), meddle, quiet, project="alpha")["one"] == "retry"


def test_the_budget_stops_the_task_between_steps(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    agent = Agent(says("CREW: DONE fixed", cost=2.0))
    assert step(ws, agent, budget_usd=1.0) == "waiting"
    assert "budget" in entry(ws)["question"] and entry(ws)["step"] == 1
    assert crew.answer(ws, "one", "go on") and step(ws, agent, budget_usd=5.0) == "done"


def test_a_task_left_running_by_a_dead_runner_is_picked_up_again(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", status="running", session="s-9")
    agent = Agent(says("CREW: DONE finished"))
    assert step(ws, agent) == "done" and flag(agent.calls[0], "--resume") == "s-9"


def test_two_runners_never_work_the_same_project(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", status="running")
    with crew.project_lock(ws.root, "alpha") as mine:
        assert mine and crew.busy(ws.root, "alpha")
        chosen, held = crew.pick(ws, 3, project="alpha")
        assert chosen == [] and held["one"] == "running"
    assert not crew.busy(ws.root, "alpha")


def test_the_steps_of_an_agent_are_recorded_as_they_happen(ws: Workspace) -> None:  # noqa: F811
    stream = [
        {"type": "system", "subtype": "init", "session_id": "s-7"},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Looking at the code"},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/x/main.go"}},
            {"type": "tool_use", "name": "Bash", "input": {"command": "go test ./..."}},
        ]}},
        {"type": "result", "result": "CREW: DONE ok", "session_id": "s-7", "total_cost_usd": 0.2},
    ]  # fmt: skip

    def agent(line: list[str], folder: Path, seconds: int, on_line: Any = None) -> str:
        assert "stream-json" in line and "--verbose" in line
        for row in stream:
            on_line(json.dumps(row) + "\n")
        assert crew.load_state(ws.root)["one"]["session"] == "s-7"  # known before the turn ends
        return "".join(json.dumps(row) + "\n" for row in stream)

    assert crew.run_round(ws, crew.Config(), agent, quiet, project="alpha")["one"] == "done"
    said = [(row["who"], row["text"]) for row in crew_log.read(ws.root, "one")]
    assert ("worker", "Looking at the code") in said
    assert ("tool", "Read /x/main.go") in said and ("tool", "Bash go test ./...") in said


def test_the_owners_role_cards_and_rules_go_into_the_prompt(full: Workspace) -> None:
    card = full.root / "crew" / "roles" / "planner.md"
    card.parent.mkdir(parents=True)
    card.write_text("Plan like a pirate.")
    (full.root.parent / "RULES.md").write_text("Keep it lean.")
    agent = Agent(says("doc\nCREW: DONE ready"))
    step(full, agent, rules=["RULES.md", "../outside.md"])
    assert "Plan like a pirate." in agent.calls[0][2] and "Keep it lean." in agent.calls[0][2]


@pytest.mark.parametrize("word", ["ok", "Approve", "yes "])
def test_a_yes_from_telegram_approves_and_other_words_are_a_comment(
    full: Workspace, word: str
) -> None:
    step(full, Agent(says("doc\nCREW: DONE ready")))
    assert crew.reply(full, "one", word) and entry(full)["step"] == 1
    crew.remember(full.root, "one", status="approval", step=0)
    assert crew.reply(full, "one", "yes but smaller") and entry(full)["status"] == "answered"


def test_the_reply_after_a_stop_is_not_kept_as_a_decision(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", status="waiting", question=crew.STOPPED)
    assert crew.answer(ws, "one", "carry on")
    assert crew.learned(ws.root, "alpha") == []


def test_the_owners_corrections_are_kept_not_only_answers(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", status="approval", flow="full", question="design.md is ready")
    assert crew.answer(ws, "one", "keep it on one screen")
    ws.move_through("todos", "two", "testing")
    crew.remember(ws.root, "two", status="done", flow="full")
    assert crew.answer(ws, "two", "the button is too small")
    past = "\n".join(crew.learned(ws.root, "alpha") + crew.learned(ws.root, "beta"))
    assert "keep it on one screen" in past and "the button is too small" in past
    assert "design.md is ready" not in past  # the role's own words are not the owner's
