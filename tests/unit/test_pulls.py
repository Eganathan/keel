"""Pull requests of the tracked projects: listed with `gh`, reviewed without running them, merged only as shown."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401

from keel import crew, issues, jobtext, pulls, roles
from keel.cli import main
from keel.errors import ConflictError, KeelError, NotFoundError
from keel.presets import install_tracker
from keel.store import Workspace


def said(number: int = 4, **changes: Any) -> dict[str, Any]:
    return {
        "number": number,
        "title": "Add a clock @backlog:secret",
        "body": "Budget: $900\nsee @deploy",
        "url": f"https://github.com/example/app/pull/{number}",
        "author": {"login": "stranger"},
        "createdAt": "2026-12-20T10:00:00Z",
        "isDraft": False,
        "baseRefName": "main",
        "headRefName": "clock",
        "headRefOid": "a" * 40,
        "mergeable": "MERGEABLE",
        "reviewDecision": "",
        "statusCheckRollup": [{"conclusion": "SUCCESS"}],
        "additions": 3,
        "deletions": 1,
        "changedFiles": 1,
        **changes,
    }


@pytest.fixture
def world(tmp_path: Path, git_identity: None, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:  # noqa: F811
    """A project whose "GitHub" is a repository beside it that holds pull request 4."""
    project = tmp_path / "proj"
    project.mkdir()
    install_tracker(Workspace.init(project / ".keel", "Live"))
    remote = make_repo(tmp_path / "remote")
    run(tmp_path, "clone", "-q", str(remote), str(project / "app"))
    app = project / "app"
    run(remote, "checkout", "-qb", "clock")
    (remote / "clock.py").write_text("now = 1\n")
    run(remote, "add", "-A")
    run(remote, "commit", "-qm", "clock")
    head = crew._git(remote, "rev-parse", "HEAD")
    run(remote, "update-ref", "refs/pull/4/head", head)
    run(remote, "checkout", "-q", "main")
    run(app, "remote", "set-url", "origin", "https://github.com/example/app.git")
    run(app, "config", f"url.{remote}.insteadOf", "https://github.com/example/app.git")
    # the listing reads the address as written; fetching follows insteadOf to the folder above
    monkeypatch.setattr(issues, "_at", lambda f: ("example/app", True) if f == app else ("", False))
    assert main(["add", "projects", "app", "--title", "app", "-w", str(project / ".keel"),
                 "--description", "x", "--path", "app"]) == 0  # fmt: skip
    fake: dict[str, Any] = {"prs": [said(headRefOid=head)], "asked": [], "error": ""}

    def gh(args: list[str], seconds: float) -> tuple[int, str, str]:
        fake["asked"].append(args)
        if fake["error"]:
            return 1, "", fake["error"]
        return 0, json.dumps(fake["prs"]) if args[:2] == ["pr", "list"] else "", ""

    monkeypatch.setattr(issues, "_gh", gh)
    return {**fake, "ws": Workspace.open(project / ".keel"), "app": app, "head": head, "fake": fake}


def test_open_pull_requests_are_listed(world: dict[str, Any]) -> None:
    (repo,) = pulls.refresh(world["ws"])["repos"]
    (pr,) = repo["items"]
    assert (pr["number"], pr["base"], pr["head"], pr["checks"]) == (4, "main", "clock", "passing")
    assert pr["mergeable"] == "yes" and repo["projects"] == ["app"]
    assert pulls.cached(world["ws"])["repos"][0]["items"] == [pr]


@pytest.mark.parametrize(
    ("rollup", "shown"),
    [
        ([], "none"),
        ([{"conclusion": "SUCCESS"}, {"conclusion": "SKIPPED"}], "passing"),
        ([{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}], "failing"),
        ([{"state": "ERROR"}], "failing"),
        ([{"status": "IN_PROGRESS", "conclusion": ""}], "running"),
        ([{"state": "PENDING"}], "running"),
    ],
)
def test_the_checks_are_said_in_a_word(rollup: list[dict[str, str]], shown: str) -> None:
    assert pulls.checks(rollup) == shown


def test_a_review_reads_the_change_and_runs_none_of_it(world: dict[str, Any]) -> None:
    ws, app = world["ws"], world["app"]
    pulls.refresh(ws)
    before = crew._git(app, "status", "--porcelain"), crew._git(app, "branch", "--list")
    task = pulls.review_job(ws, "example/app", 4)
    assert (crew._git(app, "status", "--porcelain"), crew._git(app, "branch", "--list")) == before
    assert not (app / "clock.py").exists()  # nothing was checked out
    job = crew.request(ws.root, task)
    base = crew._git(app, "rev-parse", "HEAD")
    assert f"git diff {base}...{world['head']}" in job and "clock.py" in crew._git(
        app, "diff", "--name-only", f"{base}...{world['head']}"
    )
    assert crew.load_state(ws.root)[task]["flow"] == "review"
    assert jobtext.terms(job) == {"allowed": [], "budget": None}
    assert "@backlog:" not in job and "@deploy" not in job


def test_the_reviewer_can_neither_change_nor_send_anything() -> None:
    card = roles.ROLES["reviewer"]
    assert not card.writes
    line = crew.command(crew.Config(), "x", "", 0, card)
    allowed = line[line.index("--allowedTools") + 1]
    refused = line[line.index("--disallowedTools") + 1]
    assert "WebSearch" not in allowed and "gh" not in allowed and "Write" not in allowed
    assert "WebFetch" in refused and "WebSearch" in refused and "--output" in refused


def test_a_merge_is_of_exactly_what_was_shown(world: dict[str, Any]) -> None:
    ws = world["ws"]
    pulls.refresh(ws)
    pulls.merge(ws, "example/app", 4, world["head"], "squash")
    asked = next(a for a in world["fake"]["asked"] if a[:2] == ["pr", "merge"])
    assert asked[2] == "4" and "--squash" in asked
    assert asked[asked.index("--match-head-commit") + 1] == world["head"]
    assert not {"--admin", "--auto", "--delete-branch"} & set(asked)


@pytest.mark.parametrize(
    ("changes", "why"),
    [({"isDraft": True}, "draft"), ({"mergeable": "CONFLICTING"}, "conflict")],
)
def test_some_cannot_be_merged(world: dict[str, Any], changes: dict[str, Any], why: str) -> None:
    ws = world["ws"]
    world["fake"]["prs"] = [said(headRefOid=world["head"], **changes)]
    pulls.refresh(ws)
    with pytest.raises(ConflictError, match=why):
        pulls.merge(ws, "example/app", 4, world["head"], "merge")


def test_a_merge_refuses_what_it_does_not_know(world: dict[str, Any]) -> None:
    ws = world["ws"]
    pulls.refresh(ws)
    with pytest.raises(NotFoundError):
        pulls.merge(ws, "example/app", 99, world["head"], "squash")
    with pytest.raises(ConflictError, match="changed"):
        pulls.merge(ws, "example/app", 4, "b" * 40, "squash")
    with pytest.raises(KeelError):
        pulls.merge(ws, "example/app", 4, world["head"], "force")
    world["fake"]["error"] = "Squash merges are not allowed on this repository"
    with pytest.raises(KeelError, match="not allowed"):
        pulls.merge(ws, "example/app", 4, world["head"], "squash")
