"""The Issues page's API: what is cached, a fresh read on request, and a job's text to fill the Crew form with."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401
from tests.ui.test_server import Client, serve

from keel import issues
from keel.cli import main
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def live(tmp_path: Path, git_identity: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:  # noqa: F811
    project = tmp_path / "proj"
    project.mkdir()
    install_tracker(Workspace.init(project / ".keel", "Live"))
    app = make_repo(project / "app")
    run(app, "remote", "add", "origin", "https://github.com/example/app.git")
    assert main(["add", "projects", "app", "--title", "app", "-w", str(project / ".keel"),
                 "--description", "x", "--path", "app"]) == 0  # fmt: skip
    found = [{"number": 3, "title": "Login loops", "body": "It loops.", "author": {"login": "stranger"},
              "url": "https://github.com/example/app/issues/3", "labels": [], "createdAt": "2026-12-20T10:00:00Z"}]  # fmt: skip
    monkeypatch.setattr(issues, "_gh", lambda args, seconds: (0, json.dumps(found), ""))
    yield from serve(project / ".keel", project)


def test_the_page_reads_the_cache_and_refreshes_on_request(live: Client) -> None:
    before = live.get("/api/issues")[1]
    assert before["repos"] == [] and before["stale"]
    assert live.post("/api/issues/refresh", {}, api_header=False)[0] == 403
    status, seen = live.post("/api/issues/refresh", {})
    assert status == 200 and not seen["stale"]
    (repo,) = seen["repos"]
    (issue,) = repo["items"]
    assert repo["projects"] == ["app"] and "Fixes #3" in issue["job"] and "body" not in issue
    assert live.get("/api/issues")[1]["repos"] == seen["repos"]
    assert live.get("/api/state")[1]["issues"] == 1


def test_the_page_is_served(live: Client) -> None:
    assert "/static/issues.js" in live.request("GET", "/")[1].decode()
    assert live.request("GET", "/static/issues.js")[0] == 200


def test_comment_and_close_are_the_owners_clicks(live: Client) -> None:
    live.post("/api/issues/refresh", {})
    what = {"repo": "example/app", "number": 3}
    assert live.post("/api/issues/comment", {**what, "text": "hi"}, api_header=False)[0] == 403
    assert (
        live.post("/api/issues/close", {**what, "reason": "completed"}, api_header=False)[0] == 403
    )
    assert live.post("/api/issues/comment", {**what, "text": "hi"})[0] == 200
    assert live.post("/api/issues/close", {**what, "reason": "completed"})[0] == 200
    assert (
        live.post("/api/issues/comment", {"repo": "example/app", "number": 9, "text": "hi"})[0]
        == 404
    )
