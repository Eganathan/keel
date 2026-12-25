"""Pull requests of the tracked projects: listed through an add-on, reviewed without running them, merged only as shown."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.addonkit import fake_host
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
        "author": "stranger",
        "created": "2026-12-20T10:00:00Z",
        "draft": False,
        "base": "main",
        "head": "clock",
        "sha": "a" * 40,
        "ref": "refs/pull/4/head",
        "mergeable": "yes",
        "checks": "passing",
        "added": 3,
        "removed": 1,
        "files": 1,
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
    fake = fake_host(monkeypatch, {"answer": [said(sha=head)]})
    return {**fake, "ws": Workspace.open(project / ".keel"), "app": app, "head": head, "fake": fake}


def test_open_pull_requests_are_listed(world: dict[str, Any]) -> None:
    (repo,) = pulls.refresh(world["ws"])["repos"]
    (pr,) = repo["items"]
    assert (pr["number"], pr["base"], pr["head"], pr["checks"]) == (4, "main", "clock", "passing")
    assert pr["mergeable"] == "yes" and repo["projects"] == ["app"]
    assert pulls.cached(world["ws"])["repos"][0]["items"] == [pr]


@pytest.mark.parametrize("ref", ["--upload-pack=x", "refs/../x", "main", "refs/a b", ""])
def test_a_ref_that_is_not_one_is_never_given_to_git(world: dict[str, Any], ref: str) -> None:
    world["fake"]["answer"] = [said(ref=ref, mergeable="odd", checks="odd", sha="--x")]
    (pr,) = pulls.refresh(world["ws"])["repos"][0]["items"]
    assert (pr["ref"], pr["sha"], pr["mergeable"], pr["checks"]) == ("", "", "unknown", "none")
    with pytest.raises(ConflictError):
        pulls.review_job(world["ws"], "example/app", 4)
    with pytest.raises(ConflictError):
        pulls.merge(world["ws"], "example/app", 4, "", "squash")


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
    asked = next(a for call, a in world["fake"]["asked"] if call == "pulls.merge")
    assert (asked["number"], asked["sha"], asked["method"]) == (4, world["head"], "squash")


@pytest.mark.parametrize(
    ("changes", "why"),
    [({"draft": True}, "draft"), ({"mergeable": "conflict"}, "conflict")],
)
def test_some_cannot_be_merged(world: dict[str, Any], changes: dict[str, Any], why: str) -> None:
    ws = world["ws"]
    world["fake"]["answer"] = [said(sha=world["head"], **changes)]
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
