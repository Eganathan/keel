"""Trying and sending finished work: only main, only forward, only after the check, only through the guard."""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_bare, make_repo, run  # noqa: F401

from keel import guard, ship
from keel.errors import ConflictError, KeelError
from keel.store import Workspace

COMMAND = [sys.executable, "-m", "keel"]


@pytest.fixture
def repo(tmp_path: Path, git_identity: None) -> Path:  # noqa: F811
    Workspace.init(tmp_path / "hub", "Hub")
    bare = make_bare(tmp_path / "remote.git")
    folder = make_repo(tmp_path / "app")
    run(folder, "remote", "add", "origin", str(bare))
    run(folder, "push", "-q", "-u", "origin", "main")
    guard.install(folder, tmp_path / "hub", COMMAND)
    (folder / "new.txt").write_text("x\n")
    run(folder, "add", "new.txt")
    run(folder, "commit", "-q", "-m", "Add a thing")
    return folder


def remote_head(folder: Path) -> str:
    return run(folder.parent / "remote.git", "log", "-1", "--format=%s", "main").strip()


def test_the_owners_click_pushes_through_the_guard_and_leaves_no_yes_behind(repo: Path) -> None:
    ready = ship.plan(repo)
    assert ready["why"] == "" and [c["subject"] for c in ready["commits"]] == ["Add a thing"]
    assert not ready["publishes"]
    ship.ship(repo, repo.parent / "hub", ["true"])
    assert remote_head(repo) == "Add a thing"
    assert not guard.approval_valid(repo) and ship.plan(repo)["why"] == "there is nothing to push"


def test_a_failing_check_or_a_dirty_folder_or_another_branch_stops_it(repo: Path) -> None:
    with pytest.raises(ConflictError, match="`false` fails"):
        ship.ship(repo, repo.parent / "hub", ["false"])
    (repo / "half.txt").write_text("not done\n")
    assert "uncommitted" in ship.plan(repo)["why"]
    (repo / "half.txt").unlink()
    run(repo, "checkout", "-q", "--detach")  # the guard will not let a test make a branch
    assert "only main or master" in ship.plan(repo)["why"]
    assert remote_head(repo) == "first"


def test_a_remote_that_moved_on_is_not_overwritten(repo: Path) -> None:
    other = repo.parent / "other"
    run(repo.parent, "clone", "-q", str(repo.parent / "remote.git"), str(other))
    (other / "theirs.txt").write_text("y\n")
    run(other, "add", "theirs.txt")
    run(other, "commit", "-q", "-m", "Theirs")
    run(other, "push", "-q")
    with pytest.raises(ConflictError, match="moved on"):
        ship.ship(repo, repo.parent / "hub", [])
    assert remote_head(repo) == "Theirs"


def test_a_push_that_runs_a_workflow_is_said_to_publish(repo: Path) -> None:
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "deploy.yml").write_text(
        "on:\n  push:\n    branches: [main]\n"
    )
    assert ship.plan(repo)["publishes"]


def test_a_preview_serves_the_project_and_stops(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("hello preview")
    url = ship.start_preview("p", tmp_path, {})
    try:
        with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - our own localhost server
            assert b"hello preview" in response.read()
        assert ship.start_preview("p", tmp_path, {}) == url == ship.preview_url("p")
    finally:
        assert ship.stop_preview("p")
    assert ship.preview_url("p") == "" and not ship.stop_preview("p")


def test_a_module_in_the_project_is_not_run_by_the_preview(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("hello")
    (tmp_path / "http").mkdir()
    (tmp_path / "http" / "__init__.py").write_text("open('ran', 'w').close()\n")
    ship.start_preview("planted", tmp_path, {})
    try:
        assert not (tmp_path / "ran").exists()
    finally:
        ship.stop_preview("planted")


def test_how_to_serve_comes_from_the_owner_or_the_project(tmp_path: Path) -> None:
    with pytest.raises(KeelError, match="no preview"):
        ship.preview_command(tmp_path, {}, 1)
    (tmp_path / "hugo.toml").write_text("")
    assert ship.preview_command(tmp_path, {}, 1)[0][:2] == ["hugo", "server"]
    own = {"command": "npm run dev -- --port {port}", "url": "http://localhost:{port}/app/"}
    assert ship.preview_command(tmp_path, own, 7) == (
        ["npm", "run", "dev", "--", "--port", "7"],
        "http://localhost:7/app/",
    )


def test_only_the_commits_the_owner_saw_are_pushed(repo: Path) -> None:
    seen = ship.plan(repo)["head"]
    (repo / "later.txt").write_text("z\n")
    run(repo, "add", "later.txt")
    run(repo, "commit", "-q", "-m", "Later")
    with pytest.raises(ConflictError, match="newer commits"):
        ship.ship(repo, repo.parent / "hub", [], seen)
    assert remote_head(repo) == "first"
