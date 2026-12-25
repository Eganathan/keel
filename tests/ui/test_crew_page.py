"""The Crew page's API: give a job, follow it, answer and approve, and never start an agent unasked."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo, run
from tests.ui.test_server import Client, serve

from keel import crew, crew_log, goals, skills
from keel.model import Item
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
        "/api/crew/new",
        {"project": "app", "prompt": "add a clock", "flow": "full", **body},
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
    assert row["steps"] == ["Planner", "Worker", "QA"]

    ws = ws_of(root)
    crew_log.add(ws.root, task, "planner", "reading the code")
    crew.documents_path(ws.root, task).mkdir(parents=True, exist_ok=True)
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


def test_a_job_can_be_discarded_and_stays_readable(live: Client, root: Path) -> None:
    task = new(live)[1]["id"]
    assert live.post("/api/crew/discard", {"id": task})[0] == 200
    ws = ws_of(root)
    item = ws.get_item(crew.TODOS, task)
    assert item.state == "dropped" and item.fields["drop_reason"]
    assert live.get("/api/crew")[1]["tasks"][0]["status"] == "closed"
    assert live.get(f"/api/crew/task?id={task}")[1]["log"][0]["text"] == "add a clock"
    assert live.post("/api/crew/discard", {"id": task})[0] == 409


def test_a_job_can_be_deleted_with_all_it_wrote(live: Client, root: Path) -> None:
    task = new(live)[1]["id"]
    ws = ws_of(root)
    crew.documents_path(ws.root, task).mkdir(parents=True, exist_ok=True)
    (crew.documents_path(ws.root, task) / "design.md").write_text("x\n")
    crew.remember(ws.root, task, status="approval")
    assert live.post("/api/crew/delete", {"id": task})[0] == 200
    assert not ws.list_items(crew.TODOS) and task not in crew.load_state(ws.root)
    assert not crew_log.path(ws.root, task).exists()
    assert not crew.documents_path(ws.root, task).exists()
    assert live.post("/api/crew/delete", {"id": task})[0] == 404


@pytest.mark.parametrize("act", ["discard", "delete"])
def test_a_working_agent_is_stopped_first(live: Client, root: Path, act: str) -> None:
    task = new(live)[1]["id"]
    ws = ws_of(root)
    agent = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        with crew.project_lock(ws.root, "app") as held:
            assert held
            crew.remember(ws.root, task, status="running", pid=agent.pid, detached=False)
            assert live.post(f"/api/crew/{act}", {"id": task})[0] == 409
            assert agent.poll() is None and ws.get_item(crew.TODOS, task).state == "open"
            crew.remember(ws.root, task, detached=True)
            assert live.post(f"/api/crew/{act}", {"id": task})[0] == 200
        assert agent.wait(timeout=10) != 0
    finally:
        agent.kill()


def test_a_finished_job_can_be_discarded(live: Client, root: Path) -> None:
    task = new(live)[1]["id"]
    ws = ws_of(root)
    ws.move_through(crew.TODOS, task, "testing")  # as the crew leaves finished work
    crew.remember(ws.root, task, status="done")
    status, result = live.post("/api/crew/discard", {"id": task})
    assert status == 200, result
    assert ws_of(root).get_item(crew.TODOS, task).state == "dropped"


def test_the_project_manager_decides_and_the_owner_may_change_the_team(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live, flow="auto")[1]["id"]
    ws = ws_of(root)
    assert (crew.documents_path(ws.root, task) / "request.md").read_text() == "add a clock\n"
    crew.remember(ws.root, task, status="approval", kind="feature", session="s")
    row = live.get(f"/api/crew/task?id={task}")[1]["task"]
    assert (row["role"], row["kind"], row["asks_team"]) == ("Project manager", "feature", True)
    assert live.post("/api/crew/approve", {"id": task, "kind": "nonsense"})[0] == 400
    assert live.post("/api/crew/approve", {"id": task, "kind": "fix"})[0] == 200
    assert crew.load_state(ws.root)[task]["flow"] == "quick"


def test_a_job_can_be_paused_before_a_role_and_a_project_stopped_whole(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    first, second = new(live)[1]["id"], new(live, prompt="add a date")[1]["id"]
    assert live.post("/api/crew/pause", {"id": first, "before": ["qa"]})[0] == 200
    assert live.get(f"/api/crew/task?id={first}")[1]["task"]["pause"] == ["qa"]
    assert live.post("/api/crew/pause", {"id": first, "before": ["boss"]})[0] == 400
    assert live.post("/api/crew/halt", {"project": "app"})[1]["held"] == 2
    rows = live.get("/api/crew")[1]["tasks"]
    assert {r["status"] for r in rows} == {"waiting"} and {r["id"] for r in rows} == {first, second}
    assert live.post("/api/crew/halt", {"project": "nope"})[0] in {400, 404}


def test_the_owner_reads_and_changes_what_a_role_is_told(live: Client, root: Path) -> None:
    cards = {c["id"]: c for c in live.get("/api/crew/roles")[1]["roles"]}
    assert cards["planner"]["default_model"] == "opus" and not cards["planner"]["writes"]
    body = {"id": "worker", "added": "reuse components", "model": "opus"}
    assert live.post("/api/crew/role", body)[0] == 200
    cards = {c["id"]: c for c in live.get("/api/crew/roles")[1]["roles"]}
    assert (cards["worker"]["added"], cards["worker"]["model"]) == ("reuse components", "opus")
    assert live.post("/api/crew/role", {"id": "worker", "model": ""})[0] == 200
    assert live.post("/api/crew/role", {"id": "boss", "added": "x"})[0] == 400
    assert live.post("/api/crew/role", {"id": "qa", "model": "gemini"})[0] == 400


def test_skills_are_given_checked_and_accepted_from_the_page(
    live: Client, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published = {"text": "one\n"}
    monkeypatch.setattr(skills, "fetch", lambda url: published["text"])

    def keep(**body: Any) -> tuple[int, Any]:
        return live.post("/api/crew/library", {"name": "testing", **body})

    assert keep(act="add", url="https://example.com/skills/testing/skill.md")[0] == 200
    assert keep(act="give", roles=["qa"])[0] == 200
    cards = {c["id"]: c for c in live.get("/api/crew/roles")[1]["roles"]}
    assert [s["name"] for s in cards["qa"]["skills"]] == ["testing"]
    published["text"] = "two\n"
    assert "+two" in keep(act="check")[1]["diff"]
    assert keep(act="accept")[0] == 200 and keep(act="accept")[0] == 409


def test_a_jobs_screenshots_are_shown_and_nothing_else_is_read(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    folder = crew.evidence_path(ws_of(root).root, task)
    folder.mkdir(parents=True)
    (folder / "after.png").write_bytes(b"png")
    shots = live.get(f"/api/crew/task?id={task}")[1]["shots"]
    assert [s["name"] for s in shots] == ["after.png"] and shots[0]["at"] > 0
    src = live.get(f"/api/crew/shot?id={task}&name=after.png")[1]["src"]
    assert src == "data:image/png;base64,cG5n"
    assert live.get(f"/api/crew/shot?id={task}&name=../request.md")[0] == 404


def test_a_finished_job_shows_its_commits_and_is_accepted(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    ws = ws_of(root)
    app = root / "app"
    base = run(app, "rev-parse", "HEAD").strip()
    (app / "clock.txt").write_text("tick\n")
    run(app, "add", "clock.txt")
    run(app, "commit", "-qm", "Add a clock")
    crew.remember(ws.root, task, status="done", base=base)
    assert live.post("/api/crew/accept", {"id": task})[0] == 409  # nothing is in testing yet
    ws.move_through("todos", task, "testing")
    got = live.get(f"/api/crew/task?id={task}")[1]["result"]
    assert got["folder"] == "app" and [c["subject"] for c in got["commits"]] == ["Add a clock"]
    assert got["commits"][0]["pushed"] is None  # this repository has nowhere to push to
    assert live.post("/api/crew/accept", {"id": task})[0] == 200
    assert live.get(f"/api/crew/task?id={task}")[1]["task"]["status"] == "closed"


def test_a_finished_job_sent_back_stays_on_the_list(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    ws = ws_of(root)
    ws.move_through("todos", task, "in-progress")
    crew.remember(ws.root, task, status="done")
    [row] = live.get("/api/crew")[1]["tasks"]
    assert row["status"] == "queued"


def test_the_sidebar_counts_what_is_going_on(live: Client, root: Path, started: list[str]) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    first, second = new(live)[1]["id"], new(live, prompt="add a date")[1]["id"]
    ws = ws_of(root)
    crew.remember(ws.root, first, status="approval")
    crew.remember(ws.root, second, status="done")
    ws.move_through("todos", second, "testing")
    assert live.get("/api/crew/counts")[1] == {"working": 0, "needs": 1, "check": 1}


def test_a_job_page_shows_the_flow_and_draws_markdown(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live, flow="full")[1]["id"]
    ws = ws_of(root)
    folder = crew.documents_path(ws.root, task)
    (folder / "turns.jsonl").write_text(
        '{"role": "planner", "outcome": "done", "cost": 1.5, "model": "opus"}\n'
    )
    (folder / "handover.md").write_text("## What you asked for\n")
    (folder / "brief.md").write_text("brief")
    crew.remember(ws.root, task, step=1)
    crew_log.add(ws.root, task, "worker", "It is **done**.")
    crew.history_path(ws.root, task).write_text(
        "## Worker (haiku)\nMade it.\n- ✓ a tick in the reply\n\n- ✓ committed\n"
        "- no check was run: nothing changed\n- ✗ no screenshot was taken\n"
    )
    data = live.get(f"/api/crew/task?id={task}")[1]
    assert data["upcoming"] == ["QA"]
    assert data["turns"][0]["cost"] == 1.5
    assert "<strong>done</strong>" in data["log"][-1]["html"]
    assert data["documents"][0] | {"html": ""} == {
        "name": "handover.md",
        "role": "Hand-over",
        "html": "",
    }
    # the checks Keel wrote, for that turn's row; not what the reply itself ticked
    assert data["records"] == [
        {
            "who": "Worker",
            "checks": [
                {"ok": True, "text": "committed"},
                {"ok": None, "text": "no check was run: nothing changed"},
                {"ok": False, "text": "no screenshot was taken"},
            ],
        }
    ]


def test_ship_and_try_are_for_finished_work(live: Client, root: Path, started: list[str]) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    assert live.post("/api/crew/ship", {"id": task})[0] == 409
    plan = live.get(f"/api/crew/ship?id={task}")[1]
    assert plan["project"] == "app" and "remote" in plan["why"]
    crew.remember(ws_of(root).root, task, status="done")
    assert live.post("/api/crew/ship", {"id": task})[0] == 409  # nothing to push it to
    assert live.post("/api/crew/discard", {"id": task})[0] == 200
    assert "that you kept" in live.post("/api/crew/ship", {"id": task})[1]["error"]
    (root / "app" / "index.html").write_text("hi")
    url = live.post("/api/crew/preview", {"id": task})[1]["url"]
    try:
        assert url.startswith("http://localhost:")
        assert live.get(f"/api/crew/task?id={task}")[1]["preview"] == url
    finally:
        assert live.post("/api/crew/preview", {"id": task, "stop": True})[1]["stopped"]


def test_commands_from_the_workspace_are_shown_and_allowed_before_they_run(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    ws = ws_of(root)
    crew.remember(ws.root, task, status="done")
    serve_it = f"{sys.executable} -P -m http.server {{port}} --bind 127.0.0.1"
    check = f"touch {root / 'ran'}"
    crew.save_setting(ws.root, "previews", {"app": {"command": serve_it}})
    crew.save_setting(ws.root, "checks", {"app": check})
    for answer in ({}, {"allow": "something else"}):
        said = live.post("/api/crew/preview", {"id": task, **answer})[1]
        assert said == {"url": "", "allow": serve_it}
    assert live.get(f"/api/crew/ship?id={task}")[1]["allow"] == check
    assert "not allowed" in live.post("/api/crew/ship", {"id": task})[1]["error"]
    assert not (root / "ran").exists()
    try:
        url = live.post("/api/crew/preview", {"id": task, "allow": serve_it})[1]["url"]
        assert url.startswith("http://localhost:")
    finally:
        live.post("/api/crew/preview", {"id": task, "stop": True})
    live.post("/api/crew/ship", {"id": task, "allow": check})
    assert live.get(f"/api/crew/ship?id={task}")[1]["allow"] == ""


def test_the_owner_rates_a_job_and_the_words_are_kept(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    for bad in (0, 6, "4", True, 2.5):
        assert live.post("/api/crew/rate", {"id": task, "rating": bad})[0] == 400
    assert live.get(f"/api/crew/task?id={task}")[1]["rated"] is None
    live.post("/api/crew/rate", {"id": task, "rating": 2})
    live.post("/api/crew/rate", {"id": task, "rating": 4, "feedback": "shorter pages"})
    data = live.get(f"/api/crew/task?id={task}")[1]
    assert (data["rated"]["rating"], data["rated"]["feedback"]) == (4, "shorter pages")
    assert data["task"]["rating"] == 4
    ws = ws_of(root)
    assert [r["rating"] for r in crew.ratings(ws.root, task)] == [2, 4]
    assert "a job rated 4/5" in crew.learnings_path(ws.root).read_text()


def test_the_steps_to_check_a_job_are_on_top_and_a_command_is_kept_only_as_shown(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    ws = ws_of(root)
    folder = crew.documents_path(ws.root, task)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "verify.md").write_text("RUN: serve --port {port}\nOPEN: /app/\n")
    data = live.get(f"/api/crew/task?id={task}")[1]
    assert "serve --port" in data["verify"] and "verify.md" not in [
        d["name"] for d in data["documents"]
    ]
    assert (data["can_try"], data["keep"]) == (False, "serve --port {port}")
    other = {"id": task, "keep": "rm -rf . {port}"}
    assert live.post("/api/crew/preview", other)[0] == 400
    assert live.post("/api/crew/preview", {"id": task, "keep": data["keep"]})[0] == 200
    assert crew.load_config(ws.root).previews["app"] == {"command": "serve --port {port}"}
    assert live.get(f"/api/crew/task?id={task}")[1]["can_try"]


def test_the_list_says_when_a_job_was_and_how_long_the_crew_worked(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    rows = [
        ("you", "do it", "10:00:00"),
        ("keel", "Worker started on haiku", "10:00:10"),
        ("keel", "Worker: done", "10:02:10"),
        ("you", "Approved.", "11:00:00"),
        ("keel", "QA started on haiku", "11:00:00"),
        ("keel", "QA: done", "11:00:30"),
    ]
    crew_log.path(ws_of(root).root, task).write_text(
        "".join(
            json.dumps({"at": f"2026-12-23T{at}+05:30", "who": who, "text": text}) + "\n"
            for who, text, at in rows
        )
    )
    row = next(r for r in live.get("/api/crew")[1]["tasks"] if r["id"] == task)
    assert (row["at"], row["seconds"]) == ("2026-12-23T10:00:00+05:30", 150)
    assert row["team"] == ["Worker", "QA"]  # everyone who took a turn, not only the latest round's


def test_the_owner_keeps_skills_of_their_own_and_the_composer_offers_them(
    live: Client, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(skills, "fetch", lambda url: "from there\n")

    def act(body: dict[str, str]) -> tuple[int, Any]:
        return live.post("/api/crew/library", body)

    assert act({"act": "save", "name": "writing", "text": "Be brief."})[0] == 200
    assert act({"act": "add", "url": "https://example.com/skills/spec/skill.md"})[0] == 200
    assert act({"act": "save", "name": "app", "text": "a project's name"})[0] == 400
    kept = {s["name"]: s for s in live.get("/api/crew/skills")[1]["skills"]}
    assert kept["writing"]["about"] == "Be brief." and kept["writing"]["url"] == ""
    assert kept["spec"]["url"] == "https://example.com/skills/spec/skill.md"
    offered = live.get("/api/crew")[1]["skills"]
    assert offered == [{"name": "spec", "kind": "skill"}, {"name": "writing", "kind": "skill"}]
    assert act({"act": "save", "name": "pay", "text": "x", "kind": "spec"})[0] == 200
    assert {"name": "pay", "kind": "spec"} in live.get("/api/crew")[1]["skills"]
    assert act({"act": "remove", "name": "pay"})[0] == 200
    live.post("/api/crew/library", {"act": "give", "name": "spec", "roles": ["worker"]})
    said = act({"act": "remove", "name": "spec"})
    assert said[0] == 409 and "Worker" in said[1]["error"]  # a role still uses it
    assert act({"act": "remove", "name": "writing"})[0] == 200
    assert [s["name"] for s in live.get("/api/crew")[1]["skills"]] == ["spec"]


def test_a_library_entry_can_be_renamed_and_its_role_keeps_it(
    live: Client, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://example.com/skills/design/skill.md"
    monkeypatch.setattr(skills, "fetch", lambda _url: "shop screens\n")
    live.post("/api/crew/library", {"act": "add", "url": url})
    live.post("/api/crew/library", {"act": "give", "name": "design", "roles": ["worker"]})
    status, said = live.post(
        "/api/crew/library",
        {
            "act": "edit",
            "name": "design",
            "to": "shop-design",
            "kind": "spec",
            "text": "shop screens\n",
        },
    )
    assert (status, said["name"]) == (200, "shop-design")
    entry = live.get("/api/crew/skills")[1]["skills"][0]
    assert (entry["name"], entry["kind"], entry["url"]) == ("shop-design", "spec", url)
    assert entry["roles"] == ["Worker"]
    worker = next(r for r in live.get("/api/crew/roles")[1]["roles"] if r["id"] == "worker")
    assert [s["name"] for s in worker["skills"]] == ["shop-design"]


def todo(root: Path, code: str, title: str) -> None:
    ws_of(root).add_item(
        Item(
            id=code,
            collection="todos",
            title=title,
            description=f"text of {code}",
            fields={"project": "app"},
        )
    )


def test_the_page_is_offered_open_items_and_looking_creates_nothing(
    live: Client, root: Path, started: list[str]
) -> None:
    todo(root, "app-login", "Fix login redirect")
    data = live.get("/api/crew")[1]
    offered = {"name": "app-login", "title": "Fix login redirect", "project": "app"}
    assert data["backlog"] == [{**offered, "kind": "backlog"}]
    assert data["tasks"] == [] and not started
    assert "crew" not in ws_of(root).get_item("todos", "app-login").tags


def test_a_job_started_from_the_backlog(live: Client, root: Path, started: list[str]) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    todo(root, "app-login", "Fix login redirect")
    status, result = new(live, prompt="@backlog:app-login keep the old address")
    assert status == 200 and result["id"] == "app-login" and result["started"]
    data = live.get("/api/crew")[1]
    assert [t["id"] for t in data["tasks"]] == ["app-login"] and data["backlog"] == []
    assert live.get("/api/crew/task?id=app-login")[1]["from_backlog"]
    status, refused = new(live, prompt="@backlog:app-login")
    assert status == 409 and "already a crew job" in refused["error"]

    assert live.post("/api/crew/delete", {"id": "app-login"})[0] == 200
    assert "crew" not in ws_of(root).get_item("todos", "app-login").tags


def test_a_finished_item_is_asked_about_before_it_is_reopened(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    todo(root, "app-old", "Old work")
    for state in ("in-progress", "testing"):
        ws_of(root).move_through("todos", "app-old", state)
    status, result = new(live, prompt="@backlog:app-old")
    assert status == 200 and "app-old is testing" in result["confirm"] and not started
    assert "crew" not in ws_of(root).get_item("todos", "app-old").tags
    status, result = new(live, prompt="@backlog:app-old", reopen=True)
    assert status == 200 and result["started"]
    assert ws_of(root).get_item("todos", "app-old").state == "in-progress"


def test_a_waiting_job_names_the_one_it_is_behind(live: Client, root: Path) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    first, second = new(live)[1]["id"], new(live, prompt="add a date")[1]["id"]
    ws = ws_of(root)
    crew.remember(ws.root, first, status="running", pid=os.getpid())
    crew_log.add(ws.root, first, "tool", "Edit index.html")
    with crew.project_lock(ws.root, "app"):
        rows = {r["id"]: r for r in live.get("/api/crew")[1]["tasks"]}
        one = live.get(f"/api/crew/task?id={second}")[1]["task"]
    title = rows[first]["title"]
    assert rows[first]["latest"]["text"] == "Edit index.html" and not rows[first]["behind"]
    assert rows[second]["behind"] == one["behind"] == title


def test_a_job_that_died_or_kept_failing_can_be_restarted(
    live: Client, root: Path, started: list[str]
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    ws = ws_of(root)
    gone = subprocess.Popen(["true"])
    gone.wait()
    crew.remember(ws.root, task, status="running", pid=gone.pid)
    row = live.get("/api/crew")[1]["tasks"][0]
    assert row["status"] == "broke" and row["broke"] == "The agent stopped unexpectedly."
    assert live.get("/api/crew/counts")[1]["needs"] == 1

    crew.remember(ws.root, task, status="waiting", failures=3, question="It failed 3 times.")
    row = live.get("/api/crew")[1]["tasks"][0]
    assert row["status"] == "waiting" and row["broke"] == "It failed 3 times."
    assert live.post("/api/crew/run", {"id": task})[1]["started"]
    after = crew.load_state(ws.root)[task]
    assert after["status"] == "retry" and after["failures"] == 0


def test_a_new_job_starts_as_it_was_written(live: Client, root: Path, started: list[str]) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    bare = {"project": "app", "prompt": "add a clock", "flow": "full"}
    status, result = live.post("/api/crew/new", bare)
    assert status == 200 and started == ["app"]
    assert crew.request(ws_of(root).root, result["id"]).strip() == "add a clock"
    assert live.post("/api/crew/review", bare)[0] == 404  # there is no coach


def test_only_the_jobs_own_commits_are_marked_as_outside_its_files(
    live: Client, root: Path
) -> None:
    app = root / "app"

    def commit(name: str) -> str:
        (app / name).write_text("x\n", encoding="utf-8")
        run(app, "add", "-A")
        run(app, "commit", "-qm", name)
        return crew._git(app, "rev-parse", "HEAD")

    live.post("/api/crew/guard", {"project": "app"})
    base = commit("start.txt")
    task = new(live, prompt="Goal: add a clock\nFiles: café.py")[1]["id"]
    crew.remember(ws_of(root).root, task, base=base, status="")

    def marked() -> list[str]:
        return list(live.get(f"/api/crew/task?id={task}")[1]["outside"])

    commit("before-it-moved.txt")
    assert marked() == []  # the job has made no commit of its own
    commit("café.py")
    crew.remember(ws_of(root).root, task, last_commit=commit("strayed.py"))
    commit("a-later-job.py")
    assert marked() == ["before-it-moved.txt", "strayed.py"]


def test_a_goal_is_planned_approved_and_followed_from_the_page(
    live: Client, root: Path, started: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    turns: list[str] = []
    monkeypatch.setattr(goals, "_think", _think_without_an_agent(turns))
    live.post("/api/crew/guard", {"project": "app"})
    status, made = live.post("/api/goals", {"act": "new", "project": "app", "goal": "Tell time"})
    assert status == 200 and turns == ["planning"]
    plan = "PLAN: a clock.\n\nJOB: app fix\nGoal: Add a clock\nEND JOB"
    answer = json.dumps({"result": plan, "session_id": "s", "total_cost_usd": 0.1})
    goals.turn(ws_of(root), made["id"], lambda *a, **k: answer)
    listed = live.get("/api/crew")[1]["goals"]
    assert [(g["goal"], g["status"], g["tasks"]) for g in listed] == [("Tell time", "plan", 0)]
    assert live.get("/api/crew/counts")[1]["needs"] == 1 and not started
    chosen = [{"number": 1, "flow": "quick", "prompt": "Goal: Add a big clock"}]
    bad = {"act": "start", "id": made["id"], "tasks": [{**chosen[0], "flow": "auto"}]}
    assert live.post("/api/goals", bad)[0] == 400
    assert live.post("/api/goals", {**bad, "tasks": chosen, "trusted": True})[0] == 200
    assert started == ["app"]
    doc = live.get(f"/api/goals?id={made['id']}")[1]
    job = doc["tasks"][0]["job"]
    assert (job["title"], job["status"], job["goal"]) == ("Add a big clock", "queued", made["id"])
    assert "session" not in doc
    for wrong in ("../config", "nothing"):
        assert live.get(f"/api/goals?id={wrong}")[0] == 404


def _think_without_an_agent(turns: list[str]) -> Any:
    def think(ws: Workspace, goal: str, status: str, /, **changes: Any) -> None:
        turns.append(status)
        goals._save(ws, goal, status=status, since=0, error="", **changes)

    return think
