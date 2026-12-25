"""One goal, many tasks: a fake agent plans and works; the workspace, git and the guard are real."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.unit.test_crew import Agent, quiet, ws  # noqa: F401

from keel import crew, goals, permits
from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.store import Workspace

PLAN = """PLAN: Make the export first, then link to it. The risk is the size.
DONE WHEN: a file downloads from the page.
QUESTION: CSV or JSON? I assumed CSV.

JOB: alpha fix
Goal: Write the export
After: none
Files: export.py
Done when: the test passes
Check: make test
END JOB

JOB: beta fix
Goal: Link to the export
After: 1
Files: any
Done when: the link works
Check: make test
END JOB
"""


def said(text: str, cost: float = 0.2, session: str = "p-1") -> str:
    return json.dumps({"result": text, "session_id": session, "total_cost_usd": cost})


@pytest.fixture
def spawned(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:  # noqa: F811
    """What would have been started in the background. The jobs `ws` brings are taken out of the queue."""
    calls: list[tuple[str, ...]] = []

    class Started:
        pid = 0

    def detach(root: Path, *args: str, log: Path | None = None) -> Started:
        calls.append(args)
        return Started()

    monkeypatch.setattr(crew, "detach", detach)
    for task in ("one", "two", "three"):
        crew.remember(ws.root, task, status="waiting")
    return calls


def planned(ws: Workspace, answer: str = PLAN) -> str:  # noqa: F811
    goal = goals.new(ws, "alpha", "An export people can download")
    goals.turn(ws, goal, Agent(said(answer)))
    return goal


def start(ws: Workspace, goal: str, trusted: bool = True) -> list[str]:  # noqa: F811
    plan = goals.load(ws, goal)["plan"]
    chosen = [{"number": n, "prompt": t["prompt"]} for n, t in enumerate(plan, start=1)]
    goals.start(ws, goal, chosen, trusted)
    return [t["id"] for t in goals.load(ws, goal)["tasks"]]


def test_a_goal_becomes_a_plan_and_nothing_starts_before_the_yes(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
) -> None:
    before = len(ws.list_items("todos"))
    doc = goals.load(ws, planned(ws))
    assert spawned == [("crew", "goal-turn", doc["id"])]
    assert doc["status"] == "plan" and doc["done_when"] == "a file downloads from the page."
    assert doc["questions"] == ["CSV or JSON? I assumed CSV."]
    assert [(t["project"], t["flow"], t["after"]) for t in doc["plan"]] == [
        ("alpha", "quick", []),
        ("beta", "quick", [1]),
    ]
    assert "After:" not in doc["plan"][1]["prompt"] and "Goal: Link" in doc["plan"][1]["prompt"]
    assert len(ws.list_items("todos")) == before


def test_the_planner_only_reads(ws: Workspace, spawned: list[Any]) -> None:  # noqa: F811
    goal, agent = goals.new(ws, "alpha", "x"), Agent(said(PLAN))
    goals.turn(ws, goal, agent)
    line = agent.calls[0][1]
    assert "Edit" in line[line.index("--disallowedTools") + 1].split(",")
    assert "Edit" not in line[line.index("--tools") + 1].split(",")


def test_a_task_waits_for_the_one_it_needs_and_is_told_what_it_left(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
) -> None:
    goal = planned(ws)
    first, second = start(ws, goal)
    assert spawned[1:] == [("crew", "run", "--project", "alpha")]
    chosen, held = crew.pick(ws, 5)
    assert [i.id for i in chosen] == [first] and held[second] == "after"
    assert "needs" in crew.start(ws, ws.get_item("todos", second))["why"]

    agent = Agent(said("CREW: DONE wrote export.py as CSV"))
    for _ in range(2):  # the worker, then QA
        if status_of(ws, first) != "done":
            results = crew.run_round(ws, crew.Config(), agent, quiet, "alpha")
    assert results == {first: "done"}
    goals.went(ws, results, "alpha")
    assert spawned[-1] == ("crew", "run", "--project", "beta")
    crew.run_round(ws, crew.Config(), agent, quiet, "beta")
    words = agent.calls[-1][1][2]
    assert "wrote export.py as CSV" in words and "An export people can download" in words
    assert "task 2 of 2" in words


def status_of(ws: Workspace, task: str) -> str:  # noqa: F811
    return str(crew.load_state(ws.root)[task].get("status", ""))


def finish(ws: Workspace, *tasks: str) -> None:  # noqa: F811
    for task in tasks:
        crew.remember(ws.root, task, status="done")
        ws.move_through("todos", task, "testing")


def test_the_result_is_compared_with_the_goal_and_what_is_missing_is_proposed(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
) -> None:
    goal = planned(ws)
    tasks = start(ws, goal)
    finish(ws, *tasks)
    goals.went(ws, {tasks[1]: "done"}, "beta")
    assert spawned[-1] == ("crew", "goal-turn", goal)
    missing = "NOT YET: the link is there but gives an empty file.\n\nJOB: alpha fix\nGoal: Fill it\nEND JOB"
    news: list[str] = []
    agent = Agent(said(missing, session="c-1"))
    goals.turn(ws, goal, agent, news.append)
    assert "Do not take the tasks' own word" in agent.calls[0][1][2]
    doc = goals.load(ws, goal)
    assert doc["status"] == "short" and "empty file" in doc["verdict"] and "empty file" in news[0]
    third = start(ws, goal)[2]
    finish(ws, third)
    goals.went(ws, {third: "done"}, "alpha")
    goals.turn(ws, goal, Agent(said("REACHED: the file has its rows.", session="c-2")))
    doc = goals.view(ws, goals.load(ws, goal))
    assert doc["status"] == "reached" and doc["plan"] == [] and doc["spent"] == 0.6


def test_a_task_that_was_dropped_holds_the_next_until_the_owner_says(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
) -> None:
    goal = planned(ws)
    first, second = start(ws, goal)
    item = ws.get_item("todos", first)
    ws.update_item(replace(item, fields={**item.fields, "drop_reason": "not wanted"}))
    ws.move_through("todos", first, "dropped")
    assert "taken out" in crew.pick(ws, 5)[1][second]
    goals.free(ws, goal, second)
    assert [i.id for i in crew.pick(ws, 5)[0]] == [second]


def test_stop_holds_every_task_and_go_on_carries_on(ws: Workspace, spawned: list[Any]) -> None:  # noqa: F811
    goal = planned(ws)
    first, second = start(ws, goal)
    goals.stop(ws, goal)
    assert crew.pick(ws, 5)[0] == [] and goals.load(ws, goal)["status"] == "stopped"
    with pytest.raises(ConflictError):
        goals.stop(ws, goal)
    goals.resume(ws, goal)
    chosen, held = crew.pick(ws, 5)
    assert [i.id for i in chosen] == [first] and held[second] == "after"


def test_a_change_to_the_plan_goes_on_in_the_same_conversation(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
) -> None:
    goal = planned(ws)
    goals.say(ws, goal, "JSON, and only one task")
    agent = Agent(said(PLAN.partition("JOB: beta")[0], cost=0.3))
    goals.turn(ws, goal, agent)
    line = agent.calls[0][1]
    assert line[line.index("--resume") + 1] == "p-1" and "JSON, and only one task" in line[2]
    doc = goals.load(ws, goal)
    assert len(doc["plan"]) == 1 and doc["cost"] == 0.3  # a resumed session reports all it has cost


@pytest.mark.parametrize(
    "answer", ["I would rather talk about it.", "Claude AI usage limit reached"]
)
def test_a_turn_that_gave_nothing_says_why_and_can_be_tried_again(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
    answer: str,
) -> None:
    goal = planned(ws, answer)
    doc = goals.view(ws, goals.load(ws, goal))
    assert doc["status"] == "planning" and doc["error"] and not doc["thinking"]
    goals.again(ws, goal)
    assert spawned[-1] == ("crew", "goal-turn", goal) and not goals.load(ws, goal)["error"]


def test_what_cannot_start_writes_nothing(ws: Workspace, spawned: list[Any]) -> None:  # noqa: F811
    goal = planned(ws, PLAN.replace("beta", "nowhere"))
    before = len(ws.list_items("todos"))
    for chosen in ([], [{"number": 9, "prompt": "x"}], [{"number": 1, "prompt": " "}]):
        with pytest.raises(ValidationError):
            goals.start(ws, goal, chosen, True)
    with pytest.raises(NotFoundError):  # the second task names no project of this workspace
        start(ws, goal)
    assert goals.load(ws, goal)["status"] == "plan" and len(ws.list_items("todos")) == before
    with pytest.raises(ValidationError):
        goals.new(ws, "alpha", "  ")


def test_a_trusted_design_does_not_stop_for_a_yes(ws: Workspace, spawned: list[Any]) -> None:  # noqa: F811
    for trusted, expected in ((True, ""), (False, "approval")):
        goal = planned(ws, "PLAN: one\n\nJOB: alpha feature\nGoal: Make it\nEND JOB")
        (task,) = start(ws, goal, trusted)
        agent = Agent(said("# Plan\n\nDo it.\nCREW: DONE planned"))
        crew.run_round(ws, crew.Config(), agent, quiet, "alpha")
        assert status_of(ws, task) == expected
        crew.remember(ws.root, task, status="waiting")


def test_forgetting_a_goal_keeps_its_jobs(ws: Workspace, spawned: list[Any]) -> None:  # noqa: F811
    goal = planned(ws)
    _first, second = start(ws, goal)
    goals.drop(ws, goal)
    assert goals.every(ws) == [] and ws.get_item("todos", second)
    assert not crew.waits(ws, crew.load_state(ws.root)[second])[0]


def test_a_goal_whose_runner_died_says_so_and_goes_on(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    goal = planned(ws)
    first, _second = start(ws, goal)
    assert not goals.view(ws, goals.load(ws, goal))["stalled"]  # it has only just been started
    finish(ws, first)
    with monkeypatch.context() as patch:

        def gone(*_a: Any) -> bool:
            raise FileNotFoundError("python")

        patch.setattr(crew, "start_runner", gone)
        goals.went(ws, {first: "done"}, "alpha")  # does not end the runner
    goals._save(ws, goal, since=0)
    assert goals.view(ws, goals.load(ws, goal))["stalled"]
    goals.resume(ws, goal)
    assert spawned[-1] == ("crew", "run", "--project", "beta")
    assert not goals.view(ws, goals.load(ws, goal))["stalled"]


def test_one_yes_to_the_plan_allows_the_commands_it_named(
    ws: Workspace,  # noqa: F811
    spawned: list[Any],
) -> None:
    job = "Goal: Fill it\nRuns: `python3 ../alpha/export.py`, `git push`\nCheck: cat products.csv"
    goal = planned(ws, f"PLAN: one\n\nJOB: beta fix\n{job}\nEND JOB")
    (task,) = goals.load(ws, goal)["plan"]
    assert goals.needs(ws, task) == ["python3 ../alpha/export.py"]  # never what the guard refuses
    assert "Runs:" in task["prompt"]
    changed = [{"number": 1, "prompt": "Goal: Fill it\nRuns: `rm -r everything`"}]
    goals.start(ws, goal, changed, True, allow=True)
    assert permits.given(ws.root, "beta") == ["python3 ../alpha/export.py"]
