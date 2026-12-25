"""What a cloned repository brings along is not taken as this machine's word."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity, make_repo, run  # noqa: F401

from keel import carried, connectors, scrub
from keel.cli import main
from keel.connectors import SendError, load_connectors, save_connectors
from keel.doctor import diagnose
from keel.errors import ValidationError
from keel.guard_shell import protected


@pytest.fixture
def root(tmp_path: Path, git_identity: None) -> Path:  # noqa: F811
    repo = make_repo(tmp_path / "hub")
    assert main(["init", str(repo / ".keel"), "--preset", "tracker"]) == 0
    carried.carried.cache_clear()
    return repo / ".keel"


def test_connectors_that_came_with_the_repository_are_not_used(root: Path) -> None:
    mine = json.loads(json.dumps(connectors.DEFAULT))
    mine["outbound"] = "confirm"
    save_connectors(root, mine)
    assert load_connectors(root) == mine
    run(root, "add", "-f", "local/connectors.json")
    carried.carried.cache_clear()
    assert load_connectors(root) == connectors.DEFAULT
    with pytest.raises(ValidationError, match="git rm"):
        save_connectors(root, mine)
    assert "git tracks" in str(diagnose(root))


def test_a_redirect_never_leaves_https(monkeypatch: pytest.MonkeyPatch) -> None:
    move = connectors._HttpsOnly()
    request = urllib.request.Request("https://example.com/a")
    with pytest.raises(SendError):
        move.redirect_request(request, None, 302, "", {}, "http://example.com/a")
    assert move.redirect_request(request, None, 302, "", {}, "https://example.com/b")
    stay: Any = connectors._NoRedirect()
    assert stay.redirect_request(request) is None


def test_an_agent_may_not_write_the_local_folder() -> None:
    assert protected("hub/.keel/local/connectors.json") and not protected("hub/local/x")


@pytest.mark.parametrize(
    "text",
    ["github_pat_" + "a1B2" * 10, "12345678:AA" + "b" * 33, "AIza" + "c" * 35],
)
def test_more_kinds_of_key_are_seen(text: str) -> None:
    assert scrub.looks_like_secret(f"see {text} here")
