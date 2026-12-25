"""What agents may run beyond the usual: named by the planner, allowed by the owner once, on this machine only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.unit.test_crew import Agent, quiet, says, ws  # noqa: F401

from keel import crew, permits
from keel.store import Workspace


@pytest.mark.parametrize(
    ("command", "wanted"),
    [
        ("./gradlew desktopTest", ["./gradlew:*"]),
        ("cd app && cargo test --all 2>&1 | tail -20", ["cargo test:*"]),
        ("make build; go vet ./...", ["make build:*", "go vet:*"]),
        ("rm -rf build", ["rm -rf build"]),  # exact: nothing may be added to it
        ("terraform apply", ["terraform apply"]),
        ("python3 -c 'print(1)'", []),
        ("echo $(whoami)", []),
        ("git push origin main", []),  # the guard's, whatever is allowed here
        ("git commit --no-verify -m x", []),
        ("sh a.sh 'unclosed", []),
    ],
)
def test_what_a_command_needs(command: str, wanted: list[str]) -> None:
    assert permits.rules(command) == wanted


def test_a_plan_names_its_commands_and_only_new_ones_are_asked() -> None:
    plan = "## Goal\nx\n\n## Commands\n- `uv run pytest -q`\n- `./gradlew test`: all\n\n## Risks\n- `rm x`"
    commands = permits.named(plan)
    assert commands == ["uv run pytest -q", "./gradlew test"]
    assert permits.missing(commands, crew.DEFAULT_TOOLS) == ["./gradlew:*"]
    assert permits.missing(commands, ["Bash"]) == [] and permits.named("no heading `x`") == []
    assert permits.missing(["npm testing"], ["Bash(npm test:*)"]) == ["npm testing:*"]


def refused(command: str) -> str:
    raw = json.loads(says("CREW: FAILED not tested"))
    raw["permission_denials"] = [{"tool_name": "Bash", "tool_input": {"command": command}}]
    return json.dumps(raw)


def test_a_refused_command_is_allowed_once_and_then_runs(ws: Workspace) -> None:  # noqa: F811
    agent = Agent(refused("./gradlew desktopTest"), says("CREW: DONE tested"))
    crew.run_round(ws, crew.load_config(ws.root), agent, quiet)
    task = next(t for t, e in crew.load_state(ws.root).items() if e.get("permit"))
    entry = crew.load_state(ws.root)[task]
    assert entry["status"] == "waiting" and entry["failures"] == 0
    assert "./gradlew" in entry["question"]
    assert crew.permit(ws, task) and not crew.permit(ws, task)
    crew.run_round(ws, crew.load_config(ws.root), agent, quiet)
    tools = agent.calls[-1][1][agent.calls[-1][1].index("--allowedTools") + 1]
    assert "Bash(./gradlew:*)" in tools.split(",")
    assert not permits.given(ws.root, "elsewhere")


def test_everything_is_the_owners_choice_and_can_be_taken_back(tmp_path: Path) -> None:
    root = tmp_path / ".keel"
    permits.give(root, "app", [permits.EVERY])
    assert permits.tools(root, "app") == ["Bash"] and permits.tools(root, "other") == []
    assert permits.tools(tmp_path / "copy", "app") == []
    permits.take(root, "app", permits.EVERY)
    permits.give(root, permits.EVERY, [permits.EVERY])
    assert permits.tools(root, "other") == ["Bash"]


def test_a_plan_asks_before_the_work_starts(ws: Workspace) -> None:  # noqa: F811
    task = next(i.id for i in ws.list_items(crew.TODOS) if crew.TAG in i.tags)
    crew.remember(ws.root, task, flow="full")
    plan = "# Plan\n\n## Commands\n- `make test`\n- `git status`\n\nCREW: DONE a plan"
    agent = Agent(says(plan), says("CREW: DONE built"))
    crew.run_round(ws, crew.load_config(ws.root), agent, quiet)
    entry = crew.load_state(ws.root)[task]
    assert entry["status"] == "approval" and entry["permit"]["rules"] == ["make test:*"]
    assert "`make test …`" in entry["question"]
    assert crew.permit(ws, task)
    assert permits.given(ws.root, "alpha") == ["make test:*"]
    assert not crew.load_state(ws.root)[task]["status"]  # approved: the worker is next
