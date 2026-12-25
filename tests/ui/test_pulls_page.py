"""The Pull requests page's API: the list, a review started by a person, a merge made by a person."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.ui.test_server import Client, serve
from tests.unit.test_pulls import world  # noqa: F401

from keel import crew


@pytest.fixture
def live(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:  # noqa: F811
    monkeypatch.setattr(crew, "detach", lambda root, *a: type("P", (), {"pid": 0})())  # no agent
    yield from serve(world["ws"].root, world["ws"].root.parent)


def test_list_review_and_merge(live: Client, world: dict[str, Any]) -> None:  # noqa: F811
    assert live.get("/api/pulls")[1]["repos"] == []
    status, seen = live.post("/api/pulls/refresh", {})
    (pr,) = seen["repos"][0]["items"]
    assert status == 200 and pr["number"] == 4 and "body" not in pr
    assert live.get("/api/state")[1]["pulls"] == 1
    what = {"repo": "example/app", "number": 4}
    assert live.post("/api/pulls/review", what, api_header=False)[0] == 403
    status, made = live.post("/api/pulls/review", what)
    assert status == 200 and crew.load_state(world["ws"].root)[made["id"]]["flow"] == "review"
    merge = {**what, "head": pr["sha"], "method": "squash"}
    assert live.post("/api/pulls/merge", merge, api_header=False)[0] == 403
    assert not [a for a in world["fake"]["asked"] if a[:2] == ["pr", "merge"]]
    assert live.post("/api/pulls/merge", {**merge, "head": "b" * 40})[0] == 409
    assert live.post("/api/pulls/merge", merge)[0] == 200
    audit = (world["ws"].root / "local" / "audit.jsonl").read_text(encoding="utf-8")
    assert "pull_merge" in audit and "pull_review" in audit


def test_no_mcp_tool_can_merge() -> None:
    named = [f.stem for f in (Path(__file__).parents[2] / "spec" / "mcp").glob("*.json")]
    assert named and not [name for name in named if "merge" in name or "pull" in name]
