"""The software factory: a crew task moving through roles, with the owner's approval between them. A fake agent
stands in for `claude -p`; the workspace, git and the guard are real."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401
from tests.unit.test_crew import quiet, says, status, ws  # noqa: F401

from keel import crew, crew_log, roles, shot, skills, team
from keel.errors import ValidationError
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


def test_a_full_task_waits_for_its_design_then_is_built_and_tested(full: Workspace) -> None:
    agent = Agent(says("## Design\nthe plan of it\nCREW: DONE design ready"))
    assert step(full, agent) == "approval"
    assert "the plan of it" in document(full, "design.md")
    first = agent.calls[0]
    assert (
        "Edit" in flag(first, "--disallowedTools") and flag(first, "--permission-mode") == "default"
    )
    assert step(full, agent) is None  # nothing moves without the owner
    assert crew.approve(full, "one") and not crew.approve(full, "one")

    agent = Agent(says("CREW: DONE built"))
    assert step(full, agent) == "next"
    assert step(full, agent) == "done"
    assert [roles.title_of(line[2]) for line in agent.calls] == ["Worker", "QA"]
    assert "the plan of it" in agent.calls[0][2] and "--resume" not in agent.calls[0]
    assert flag(agent.calls[0], "--disallowedTools") == ""
    assert "## Planner" in agent.calls[0][2]  # what happened before is handed on
    assert full.get_item("todos", "one").state == "testing"
    assert entry(full)["total_cost"] == pytest.approx(1.5)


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


def test_a_follow_up_on_finished_work_is_read_by_the_project_manager(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    agent = Agent(says("CREW: DONE fixed"))
    step(ws, agent), step(ws, agent)
    assert crew.answer(ws, "one", "also the title")
    assert ws.get_item("todos", "one").state == "in-progress"
    agent = Agent(says("KIND: fix\nCREW: DONE the title too"))
    assert step(ws, agent) == "next"
    assert titles(agent) == ["Project manager"] and "also the title" in agent.calls[0][2]
    assert "--resume" not in agent.calls[0] and entry(ws)["flow"] == "quick"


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


def test_a_job_whose_own_runner_is_gone_is_not_working(ws: Workspace) -> None:  # noqa: F811
    gone = subprocess.Popen(["true"])
    gone.wait()
    crew.remember(ws.root, "one", status="running", pid=gone.pid)
    with crew.project_lock(ws.root, "alpha"):  # another job of the project holds it
        assert not crew.is_working(ws.root, crew.load_state(ws.root)["one"], "alpha")
        assert crew.pick(ws, 3, project="alpha")[1]["one"] == "next"
        crew.remember(ws.root, "one", pid=os.getpid())
        assert crew.is_working(ws.root, crew.load_state(ws.root)["one"], "alpha")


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


# -- the project manager at the front ------------------------------------------------------------------------------


def brief(kind: str, extra: str = "") -> str:
    return says(f"## What is needed\nit\n\nKIND: {kind}\n{extra}\nCREW: DONE sized")


@pytest.fixture
def auto(ws: Workspace) -> Workspace:  # noqa: F811
    crew.remember(ws.root, "one", flow="auto")
    return ws


HOW = "## To verify\nOpen the file and read it.\n"


def with_steps(printed: str) -> str:
    """A builder's answer says how to check the work, as it is asked to."""
    out = json.loads(printed)
    if "## To verify" not in out["result"] and "CREW: DONE" in out["result"]:
        out["result"] = out["result"].replace("CREW: DONE", f"{HOW}CREW: DONE")
    return json.dumps(out)


def committing(folder_file: str, printed: str, steps: bool = True) -> Any:
    """A worker that really changes the project."""
    printed = with_steps(printed) if steps else printed

    def agent(line: list[str], folder: Path, seconds: int, on_line: Any = None) -> str:
        path = folder / folder_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.read_text() + "x\n" if path.exists() else "x\n")
        run(folder, "add", folder_file)
        run(folder, "commit", "-qm", "work")
        return printed

    return agent


def test_a_small_fix_is_sized_and_started_at_once(auto: Workspace) -> None:
    agent = Agent(brief("fix"))
    assert step(auto, agent) == "next"
    assert flag(agent.calls[0], "--model") == "haiku" and "KIND:" in agent.calls[0][2]
    assert "Edit" in flag(agent.calls[0], "--disallowedTools")
    assert "What is needed" in document(auto, "brief.md")
    assert entry(auto)["flow"] == "quick"
    agent = Agent(says("CREW: DONE fixed"), says("Done: all.\nCREW: DONE handed over"))
    assert step(auto, agent) == "next" and step(auto, agent) == "next"
    agent_closes = Agent(says("Done: all.\nCREW: DONE handed over"))
    assert step(auto, agent_closes) == "done"
    assert [roles.title_of(line[2]) for line in agent.calls] == ["Worker", "QA"]
    assert roles.title_of(agent_closes.calls[0][2]) == "Hand-over"
    assert (
        flag(agent_closes.calls[0], "--model") == "haiku" and "git log" in agent_closes.calls[0][2]
    )
    assert "Done: all." in document(auto, "handover.md")


def test_a_feature_waits_at_the_brief_and_the_owner_can_change_the_team(auto: Workspace) -> None:
    assert step(auto, Agent(brief("feature"))) == "approval"
    assert entry(auto)["kind"] == "feature" and step(auto, Agent(brief("fix"))) is None
    with pytest.raises(ValidationError):
        crew.approve(auto, "one", "sideways")
    assert crew.approve(auto, "one", "fix") and entry(auto)["flow"] == "quick"
    assert "that was fix work, not feature" in "\n".join(crew.learned(auto.root, "alpha"))


def test_a_brief_that_cannot_be_read_takes_the_careful_path(auto: Workspace) -> None:
    assert step(auto, Agent(says("no kind here\nCREW: DONE sized"))) == "approval"
    assert entry(auto)["kind"] == "feature"


def test_a_question_is_answered_without_approval_and_may_search_but_not_fetch(
    auto: Workspace,
) -> None:
    (auto.root.parent / "alpha" / "scratch.txt").write_text("the owner's own unfinished work\n")
    crew.remember(auto.root, "one", flow="research")
    agent = Agent(says("I recommend keeping it.\nCREW: DONE answered"))
    assert step(auto, agent) == "done"
    line = agent.calls[0]
    assert "WebSearch" in flag(line, "--allowedTools")
    assert "WebFetch" in flag(line, "--disallowedTools") and "Edit" in flag(
        line, "--disallowedTools"
    )
    assert "keeping it" in document(auto, "answer.md")
    assert auto.get_item("todos", "one").state == "testing"


def test_a_manager_may_raise_a_model_but_never_to_the_dearest(auto: Workspace) -> None:
    step(auto, Agent(brief("fix", "MODELS: worker=opus, qa=fable")))
    agent = Agent(says("CREW: DONE ok"))
    step(auto, agent)
    step(auto, agent)
    assert [flag(line, "--model") for line in agent.calls] == ["opus", "sonnet"]


def test_a_role_that_fails_twice_gets_the_next_model_up_once(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    agent = Agent(says("CREW: FAILED no"))
    seen = [step(ws, agent) for _ in range(3)]
    assert seen == ["retry", "retry", "waiting"]
    assert [flag(line, "--model") for line in agent.calls] == ["sonnet", "sonnet", "opus"]


def test_an_interface_change_brings_in_the_designer_whatever_the_team_said(
    ws: Workspace,  # noqa: F811
) -> None:
    crew.remember(ws.root, "one", flow="quick")
    assert step(ws, committing("web/page.css", says("CREW: DONE styled"))) == "next"
    agent = Agent(says("CREW: DONE ok"))
    assert [step(ws, agent) for _ in range(3)] == ["next", "next", "done"]
    assert [roles.title_of(line[2]) for line in agent.calls] == ["QA", "Designer", "QA"]
    assert "web/page.css" in crew.history(ws.root, "one")


def test_the_designer_is_skipped_when_nothing_seen_changed(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="ui", step=1)
    assert step(ws, committing("core.py", says("CREW: DONE built"))) == "next"
    agent = Agent(says("CREW: DONE ok"))
    assert step(ws, agent) == "done"
    assert [roles.title_of(line[2]) for line in agent.calls] == ["QA"]


def test_keel_runs_the_check_itself_sends_it_back_once_then_asks(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    broken = committing("a.py", says("CREW: DONE all tests pass"))
    for command in ("false", "true"):
        crew.allow(ws.root, "checks", "alpha", command)
    assert step(ws, broken, checks={"alpha": "false"}) == "retry"
    assert "still" not in entry(ws)["question"] and "exit 1" in entry(ws)["question"]
    assert step(ws, broken, checks={"alpha": "false"}) == "waiting"
    assert "still fails" in entry(ws)["question"]
    assert crew.answer(ws, "one", "skip that test")
    assert step(ws, broken, checks={"alpha": "true"}) == "next"


def test_a_check_from_the_workspace_waits_for_the_owner(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    built = committing("a.py", says("CREW: DONE built"))
    assert (
        step(ws, built, checks={"alpha": "false"}) == "next"
    )  # it was not run, so it did not fail
    assert "not allowed on this machine" in crew.history(ws.root, "one")


def test_a_preview_command_from_the_workspace_is_not_run_after_a_build(
    ws: Workspace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[dict[str, str]] = []
    monkeypatch.setattr("keel.crew.to_verify.section", lambda body, folder: "OPEN: /")

    def check(project: str, folder: Any, configured: dict[str, str], text: str) -> str:
        asked.append(configured)
        return ""

    monkeypatch.setattr("keel.crew.to_verify.check", check)
    crew.remember(ws.root, "one", flow="quick")
    previews = {"alpha": {"command": "serve --port {port}"}}
    step(ws, committing("a.py", says("CREW: DONE built")), previews=previews)
    assert asked == [{}]


def test_the_runner_does_not_import_from_the_folder_it_starts_in(
    ws: Workspace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines: list[list[str]] = []
    monkeypatch.setattr("keel.crew.subprocess.Popen", lambda line, **_: lines.append(line))
    assert crew.start_runner(ws, "alpha")
    assert lines[0][1:4] == ["-P", "-m", "keel"]


def test_a_job_can_be_paused_before_a_role_and_stopped_whole(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick", pause=["qa"])
    assert step(ws, Agent(says("CREW: DONE built"))) == "waiting"
    assert "Paused before QA" in entry(ws)["question"]
    assert crew.answer(ws, "one", "go") and not crew.learned(ws.root, "alpha")
    assert crew.halt(ws, "alpha") == 2 and entry(ws)["status"] == "waiting"
    assert step(ws, Agent(says("CREW: DONE no"))) is None


def test_the_owners_rules_are_added_to_a_card_and_a_replaced_card_notices_upgrades(
    ws: Workspace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built_in = roles.ROLES["worker"].brief
    roles.save_additions(ws.root, "worker", "reuse our components")
    brief = roles.role(ws.root, "worker").brief
    assert brief.startswith(built_in) and brief.endswith("reuse our components")

    roles.save_replacement(ws.root, "worker", "Only build.")
    assert (
        roles.role(ws.root, "worker").brief == f"Only build.\n\n{roles.ADDED}\nreuse our components"
    )
    assert roles.replacement(ws.root, "worker") == ("Only build.", False)
    monkeypatch.setitem(roles.ROLES, "worker", replace(roles.ROLES["worker"], brief="newer"))
    assert roles.replacement(ws.root, "worker")[1]
    roles.save_replacement(ws.root, "worker", "")
    roles.save_additions(ws.root, "worker", " ")
    assert roles.role(ws.root, "worker").brief == "newer"


def test_every_card_says_what_it_does_hands_back_and_never_does() -> None:
    for card in roles.ROLES.values():
        for part in ("Steps:", "Hand back:", "Never:", "Done when"):
            assert part in card.brief, f"{card.id} lacks {part}"


def test_the_history_lists_what_keel_checked(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    crew.allow(ws.root, "checks", "alpha", "true")
    step(ws, committing("package.json", says("CREW: DONE built")), checks={"alpha": "true"})
    past = crew.history(ws.root, "one")
    assert "- ✓ committed" in past and "- ✓ `true` passes" in past
    assert "✗ dependency files changed, look at them: package.json" in past


def test_one_setting_is_changed_and_the_rest_are_kept(ws: Workspace) -> None:  # noqa: F811
    crew.config_path(ws.root).parent.mkdir(parents=True, exist_ok=True)
    crew.config_path(ws.root).write_text('{"budget_usd": 10}')
    crew.save_setting(ws.root, "models", {"qa": "haiku"})
    cfg = crew.load_config(ws.root)
    assert cfg.budget_usd == 10 and cfg.models == {"qa": "haiku"}


def test_a_role_gets_its_saved_skills_and_a_place_for_its_pictures(
    ws: Workspace,  # noqa: F811
) -> None:
    crew.remember(ws.root, "one", flow="quick")
    path = skills.path_of(ws.root, "testing")
    path.parent.mkdir(parents=True)
    path.write_text("Test the edges.\n")
    url = "https://example.com/skills/testing/skill.md"
    agent = Agent(says("CREW: DONE ok"))
    step(ws, agent, skills={"worker": [url], "qa": ["https://example.com/skills/unsaved/skill.md"]})
    line = agent.calls[0]
    assert "Test the edges." in line[2]
    evidence = crew.evidence_path(ws.root, "one")
    assert flag(line, "--add-dir") == str(evidence) and evidence.is_dir()
    assert json.loads(flag(line, "--settings"))["env"] == {shot.EVIDENCE: str(evidence)}
    assert "Bash(keel shot:*)" in flag(line, "--allowedTools")
    step(ws, agent, skills={"worker": [url]})
    assert "Test the edges." not in agent.calls[1][2]  # QA has its own


def test_a_changed_interface_without_a_picture_is_said(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    step(ws, committing("web/page.css", says("CREW: DONE styled")))
    assert "✗ no screenshot" in crew.history(ws.root, "one")


def test_the_pictures_folder_is_absolute_however_the_workspace_was_named(
    ws: Workspace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    crew.remember(ws.root, "one", flow="quick")
    monkeypatch.chdir(ws.root.parent)
    agent = Agent(says("CREW: DONE ok"))
    step(Workspace.open(Path(".keel")), agent)
    assert Path(flag(agent.calls[0], "--add-dir")).is_absolute()


def test_a_change_to_business_logic_alone_never_gets_a_designer(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    assert step(ws, committing("core.py", says("CREW: DONE built"))) == "next"
    agent = Agent(says("CREW: DONE ok"))
    assert step(ws, agent) == "done"
    assert [roles.title_of(line[2]) for line in agent.calls] == ["QA"]


def test_every_role_that_changes_files_is_told_how_to_look_at_a_page() -> None:
    for card in roles.ROLES.values():
        assert not card.writes or "keel shot" in card.brief, card.id


# -- sending work back ---------------------------------------------------------------------------------------------


def back(what: str) -> str:
    return says(f"Not yet.\nCREW: BACK {what}")


def titles(agent: Agent) -> list[str]:
    return [roles.title_of(line[2]) for line in agent.calls]


def test_a_reviewer_sends_work_back_twice_then_the_owner_decides(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick", step=1)
    qa, worker = Agent(back("1. add the year")), Agent(says("CREW: DONE added"))
    for _ in range(2):
        assert step(ws, qa) == "next" and step(ws, worker) == "next"
    assert step(ws, qa) == "approval"
    assert "still wants changes after 2 rounds" in entry(ws)["question"]
    assert titles(qa) == ["QA"] * 3 and titles(worker) == ["Worker"] * 2
    assert "QA sent this back" in worker.calls[0][2] and "add the year" in worker.calls[0][2]
    assert "check each point again" in qa.calls[1][2]
    assert "sent back to the worker" in crew.history(ws.root, "one")

    assert crew.answer(ws, "one", "only the footer")  # one more round, in the owner's words
    assert step(ws, worker) == "next" and "only the footer" in worker.calls[-1][2]
    assert step(ws, qa) == "approval"
    assert crew.approve(ws, "one", "asis")
    assert entry(ws)["status"] == "done" and ws.get_item("todos", "one").state == "testing"


def test_only_a_reviewer_may_send_work_back(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    assert step(ws, Agent(back("redo it"))) == "retry"
    assert "only a reviewer" in entry(ws)["question"]


def test_every_turn_is_recorded_with_its_model_time_cost_and_tokens(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    printed = json.dumps(
        {
            "type": "result",
            "result": "CREW: DONE ok",
            "total_cost_usd": 0.5,
            "session_id": "s",
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 7},
        }
    )
    step(ws, Agent(printed))
    [row] = crew.turns(ws.root, "one")
    assert (row["role"], row["model"], row["outcome"]) == ("worker", "sonnet", "done")
    assert (row["cost"], row["tokens_in"], row["tokens_out"]) == (0.5, 100, 7)


def test_the_owner_is_told_when_a_job_is_ready(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick", step=1)
    heard: list[str] = []
    crew.run_round(
        ws, crew.Config(), Agent(says("CREW: DONE ok")), lambda _t, m: heard.append(m), "alpha"
    )
    assert len(heard) == 1 and "Ready for you to check" in heard[0]


# -- cost, refused tools and an optional designer -------------------------------------------------------------------


def paid(cost: float, session: str = "s1") -> str:
    out = {
        "type": "result",
        "result": "CREW: DONE ok",
        "total_cost_usd": cost,
        "session_id": session,
    }
    return json.dumps(out)


def test_a_continued_session_is_not_counted_twice(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    asks = json.loads(paid(1.5))
    asks["result"] = "CREW: QUESTION which year?"
    step(ws, Agent(json.dumps(asks)))
    assert crew.answer(ws, "one", "2020")  # continues the worker's session
    step(ws, Agent(paid(2.0)))  # which now reports 1.5 + 0.5
    assert entry(ws)["total_cost"] == 2.0
    assert [t["cost"] for t in crew.turns(ws.root, "one")] == [1.5, 0.5]


def test_a_crew_agent_is_not_offered_tools_it_would_be_refused(ws: Workspace) -> None:  # noqa: F811
    agent = Agent(says("CREW: DONE ok"))
    crew.remember(ws.root, "one", flow="quick")
    step(ws, agent)
    assert (
        "--strict-mcp-config" in agent.calls[0]
        and "do not try to read or write them" in agent.calls[0][2]
    )
    line = crew.command(crew.Config(allowed_tools=["mcp__docs__search"]), "x", "", 0)
    assert "--strict-mcp-config" not in line


@pytest.mark.parametrize("flow", ["quick", "ui"])
def test_with_the_designer_off_no_team_has_one(ws: Workspace, flow: str) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow=flow, step=1 if flow == "ui" else 0)
    worker = committing("page.css", says("CREW: DONE styled"))
    assert step(ws, worker, designer=False) == "next"
    checker = Agent(says("CREW: DONE ok"))
    assert step(ws, checker, designer=False) == "done"
    assert titles(checker) == ["QA"]


# -- follow-ups ----------------------------------------------------------------------------------------------------


def finished(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    step(ws, committing("a.txt", says("CREW: DONE built")))
    step(ws, Agent(says("CREW: DONE ok")))
    assert entry(ws)["status"] == "done"


def test_a_question_about_finished_work_is_one_small_turn(ws: Workspace) -> None:  # noqa: F811
    finished(ws)
    assert crew.answer(ws, "one", "how can I run this?")
    manager = Agent(says("Run `hugo server`.\nKIND: answer\nCREW: DONE told how to run it"))
    assert step(ws, manager) == "done"
    assert titles(manager) == ["Project manager"] and flag(manager.calls[0], "--model") == "haiku"
    assert "how can I run this?" in manager.calls[0][2] and "KIND: answer" in manager.calls[0][2]
    assert "hugo server" in document(ws, "followup.md")
    assert ws.get_item("todos", "one").state == "testing" and not entry(ws)["followup"]


def test_a_small_change_asked_afterwards_calls_the_team(ws: Workspace) -> None:  # noqa: F811
    finished(ws)
    assert crew.answer(ws, "one", "add the year")
    assert step(ws, Agent(says("Add the year.\nKIND: fix\nCREW: DONE one small change"))) == "next"
    asked: list[list[str]] = []
    built = committing("b.txt", says("CREW: DONE added"))

    def worker(line: list[str], folder: Path, seconds: int, on_line: Any = None) -> str:
        asked.append(line)
        return str(built(line, folder, seconds))

    assert step(ws, worker) == "next" and "add the year" in asked[0][2]
    assert "--resume" not in asked[0]
    checker = Agent(says("CREW: DONE ok"))
    assert step(ws, checker) == "done" and titles(checker) == ["QA"]


def test_a_follow_up_that_changes_nothing_is_not_checked(ws: Workspace) -> None:  # noqa: F811
    finished(ws)
    assert crew.answer(ws, "one", "how do I run it?")
    step(ws, Agent(says("KIND: fix\nCREW: DONE look")))  # the manager took it for work
    assert step(ws, Agent(says("CREW: DONE nothing changed"))) == "done"
    assert entry(ws)["stages"] == ["worker"]


# -- how to check the work -----------------------------------------------------------------------------------------


def verifying(steps: str) -> str:
    return says(f"Built.\n\n## To verify\n{steps}\nCREW: DONE built")


def test_the_builders_steps_are_saved_and_given_to_qa(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    built = verifying("RUN: `make run`\nType a name; it greets you.")
    assert step(ws, committing("a.txt", built)) == "next"
    assert document(ws, "verify.md").strip() == "RUN: `make run`\nType a name; it greets you."
    checker = Agent(says("CREW: DONE ok"))
    step(ws, checker)
    assert "greets you" in checker.calls[0][2] and "do not start a server" in checker.calls[0][2]


def test_a_build_without_steps_to_check_it_goes_back(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    silent = committing("a.txt", says("CREW: DONE built"), steps=False)
    assert step(ws, silent) == "retry"
    assert "To verify" in entry(ws)["question"]
    assert step(ws, Agent(verifying("Run it."))) == "next"  # no new commit needed
    assert document(ws, "verify.md").strip() == "Run it." and entry(ws)["step"] == 1


def test_a_follow_up_retried_for_its_steps_is_still_checked(ws: Workspace) -> None:  # noqa: F811
    finished(ws)
    assert crew.answer(ws, "one", "add the year")
    step(ws, Agent(says("KIND: fix\nCREW: DONE small")))
    assert step(ws, committing("b.txt", says("CREW: DONE added"), steps=False)) == "retry"
    assert step(ws, Agent(verifying("Run it."))) == "next"  # QA still looks


def test_keel_opens_the_page_named_and_sends_a_broken_one_back(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    built = committing("index.html", verifying("OPEN: /missing/"))
    assert step(ws, built) == "retry"
    assert "answers 404" in entry(ws)["question"]
    assert "Try it` fails" in crew.history(ws.root, "one")
    assert step(ws, Agent(verifying("OPEN: /index.html"))) == "next"
    assert "page opens" in crew.history(ws.root, "one")


def test_the_hand_over_starts_with_the_builders_own_steps(ws: Workspace) -> None:  # noqa: F811
    crew.remember(ws.root, "one", flow="quick")
    path = crew.documents_path(ws.root, "one")
    path.mkdir(parents=True, exist_ok=True)
    (path / "brief.md").write_text("brief\n")
    step(ws, committing("a.txt", verifying("RUN: `make run`")))
    step(ws, Agent(says("CREW: DONE ok")))
    closer = Agent(says("## What you asked for\nDone.\nCREW: DONE handed over"))
    assert step(ws, closer) == "done"
    assert document(ws, "handover.md").startswith("## To verify\n\nRUN: `make run`")
    assert "do not write steps" in closer.calls[0][2]


def test_a_role_is_handed_what_was_said_not_the_repeated_lists() -> None:
    past = (
        "## Worker\nMade it.\n\nFiles changed since the start: a.py\n\n- ✓ committed\n"
        "- ✓ screenshots: one.png\n- ✗ `pytest` fails\n\n"
        "## QA\nFixed.\n\nFiles changed since the start: a.py, b.py\n\n- ✓ `pytest` passes\n"
        "- no check was run: nothing\n- ✓ screenshots: one.png, two.png\n- ✓ no dependency files changed\n"
    )
    told = crew.for_a_role(past)
    assert "Made it." in told and "✗ `pytest` fails" in told and "✓ `pytest` passes" in told
    assert told.count("Files changed") == 1 and "b.py" in told
    assert told.count("screenshots:") == 1 and "two.png" in told  # the latest list names them all
    assert (
        "committed" not in told and "no check was run" not in told and "no dependency" not in told
    )


def test_the_worker_leaves_what_it_learned_for_the_next_job() -> None:
    brief = roles.ROLES["worker"].brief
    assert "AGENTS.md" in brief and "next job" in brief


def test_a_writer_drafts_alone_and_the_same_writer_takes_the_corrections(auto: Workspace) -> None:
    assert step(auto, Agent(brief("write"))) == "next"
    agent = Agent(says("The draft is in posts/first.md.\nCREW: DONE drafted"))
    assert step(auto, agent) == "done"  # no QA, no designer and no steps to run it
    line = agent.calls[0]
    assert "Your role: Writer." in flag(line, "-p")
    assert "Edit" not in flag(line, "--disallowedTools")  # it writes the draft itself
    assert "WebSearch" not in flag(line, "--allowedTools")
    assert crew.answer(auto, "one", "shorter, please")
    again = Agent(says("Cut it in half.\nCREW: DONE redrafted"))
    assert step(auto, again) == "done"
    assert flag(again.calls[0], "--resume") == "s-1"  # it remembers what it wrote
    assert "shorter, please" in flag(again.calls[0], "-p")


def test_the_projects_check_shows_as_work_while_it_runs(
    auto: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, str]] = []

    def check(folder: Path, command: list[str]) -> str:
        seen.append((entry(auto)["checking"], crew_log.read(auto.root, "one")[-1]["text"]))
        return ""

    monkeypatch.setattr(team, "run_check", check)
    crew.remember(auto.root, "one", flow="quick")
    crew.allow(auto.root, "checks", "alpha", "true")
    step(auto, committing("built.txt", says("CREW: DONE built")), checks={"alpha": "true"})
    assert seen == [("true", "Checking: true")]
    assert entry(auto)["checking"] == ""


def test_a_working_agents_own_changes_are_not_a_warning(
    ws: Workspace,  # noqa: F811
) -> None:
    (ws.root.parent / "alpha" / "half-done.txt").write_text("x")
    with crew.project_lock(ws.root, "alpha"):
        told = crew.start(ws, ws.get_item("todos", "one"))
    assert told == {"started": False, "why": "an agent is at work there; this one follows"}
