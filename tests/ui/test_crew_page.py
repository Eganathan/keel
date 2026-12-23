"""The Crew page's API: give a job, follow it, answer and approve, and never start an agent unasked."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo
from tests.ui.test_server import Client, serve

from keel import crew, crew_log
from keel.presets import install_tracker
from keel.store import Workspace

__all__ = ["git_identity"]


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Projects a runner was asked for; no agent is ever really started."""
    asked: list[str] = []

    def start(ws: Workspace, project: str) -> bool:
        asked.append(project)
        return True

    monkeypatch.setattr(crew, "start_runner", start)
    return asked


@pytest.fixture
def root(tmp_path: Path, git_identity: None) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    ws = Workspace.init(project / ".keel", "Live")
    install_tracker(ws)
    make_repo(project / "app")
    return project


@pytest.fixture
def live(root: Path, started: list[str]) -> Iterator[Client]:
    for client in serve(root / ".keel", root):
        client.post("/api/projects/track", {"paths": ["app"]})
        yield client


def ws_of(root: Path) -> Workspace:
    return Workspace.open(root / ".keel")


def new(live: Client, **body: Any) -> tuple[int, Any]:
    return live.post(
        "/api/crew/new", {"project": "app", "prompt": "add a clock", "flow": "full", **body}
    )


def test_a_project_without_the_guard_says_so_and_can_be_guarded(
    live: Client, root: Path, started: list[str]
) -> None:
    project = live.get("/api/crew")[1]["projects"][0]
    assert project["id"] == "app" and not project["ready"] and "guard" in project["why"]
    status, result = new(live)
    assert status == 200 and not result["started"] and "guard" in result["why"] and not started
    assert live.post("/api/crew/guard", {"project": "app"})[0] == 200
    assert live.get("/api/crew")[1]["projects"][0]["ready"]
    assert live.post("/api/crew/run", {"id": result["id"]})[1]["started"] and started == ["app"]


def test_a_job_is_queued_with_its_flow_and_followed(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    status, result = new(live)
    assert status == 200 and result["started"] and started == ["app"]
    task = result["id"]
    row = live.get("/api/crew")[1]["tasks"][0]
    assert (row["id"], row["flow"], row["status"], row["role"]) == (
        task,
        "full",
        "queued",
        "Planner",
    )
    assert row["steps"] == ["Planner", "Project manager", "Worker", "QA", "Designer", "QA"]

    ws = ws_of(root)
    crew_log.add(ws.root, task, "planner", "reading the code")
    crew.documents_path(ws.root, task).mkdir(parents=True)
    (crew.documents_path(ws.root, task) / "design.md").write_text("## Goal\n<b>x</b>\n")
    crew.remember(ws.root, task, status="approval", question="design.md is ready", session="s")
    seen = live.get(f"/api/crew/task?id={task}")[1]
    assert [r["text"] for r in seen["log"]] == ["add a clock", "reading the code"]
    assert seen["documents"][0]["name"] == "design.md"
    assert (
        "<h2>Goal</h2>" in seen["documents"][0]["html"]
        and "<b>" not in seen["documents"][0]["html"]
    )
    assert live.get(f"/api/crew/task?id={task}&since=1")[1]["log"][0]["text"] == "reading the code"
    assert seen["task"]["status"] == "approval"

    assert live.post("/api/crew/approve", {"id": task})[1]["started"]
    assert crew.load_state(ws.root)[task]["step"] == 1
    assert live.post("/api/crew/approve", {"id": task})[0] == 409
    crew.remember(ws.root, task, status="waiting", question="which?")
    assert live.post("/api/crew/say", {"id": task, "text": "blue"})[0] == 200
    assert crew.load_state(ws.root)[task]["answer"] == "blue" and started == ["app"] * 3


def test_bad_requests_are_refused(live: Client, started: list[str]) -> None:
    assert new(live, project="nope")[0] in {400, 404}
    assert new(live, prompt="  ")[0] == 400
    assert new(live, flow="sideways")[0] == 400
    assert live.get("/api/crew/task?id=../../etc")[0] in {400, 404}
    assert live.post("/api/crew/say", {"id": "none", "text": "x"})[0] in {404, 409}
    assert live.post("/api/crew/stop", {"id": "none"})[0] == 409
    assert live.post("/api/crew/new", {"prompt": "x"}, api_header=False)[0] == 403
    assert not started


def test_no_more_runners_start_than_the_settings_allow(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    ws = ws_of(root)
    (ws.root / "crew").mkdir()
    (ws.root / "crew" / "config.json").write_text('{"max_parallel": 0}')
    status, result = new(live)
    assert status == 200 and not result["started"] and "at once" in result["why"] and not started


def test_finished_jobs_stay_readable(live: Client, root: Path) -> None:
    task = new(live)[1]["id"]
    ws = ws_of(root)
    item = ws.get_item(crew.TODOS, task)
    ws.update_item(replace(item, fields={**item.fields, "drop_reason": "not needed"}))
    ws.move_through(crew.TODOS, task, "dropped")
    row = live.get("/api/crew")[1]["tasks"][0]
    assert (row["id"], row["status"]) == (task, "closed")
    assert live.get(f"/api/crew/task?id={task}")[1]["log"][0]["text"] == "add a clock"
