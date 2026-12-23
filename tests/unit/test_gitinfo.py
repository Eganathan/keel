"""Git answers are remembered until the repository changes, and can be asked in parallel."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_repo, run

from keel import gitinfo

__all__ = ["git_identity"]


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Every git question Keel really sends to git."""
    seen: list[tuple[str, ...]] = []
    real = subprocess.run

    def spy(command: list[str], *args: object, **kwargs: object) -> object:
        if command[:2] == ["git", "-C"] and kwargs.get("timeout") == gitinfo.SECONDS:
            seen.append(tuple(command[3:]))
        return real(command, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", spy)
    return seen


@pytest.fixture
def repo(tmp_path: Path, git_identity: None) -> Path:
    return make_repo(tmp_path / "app")


def commit(folder: Path, name: str) -> None:
    (folder / name).write_text(name)
    run(folder, "add", ".")
    run(folder, "commit", "-q", "-m", name)


def test_the_same_question_is_asked_once_while_nothing_changes(
    repo: Path, asked: list[tuple[str, ...]]
) -> None:
    for _ in range(3):
        assert gitinfo.run_git(repo, "branch", "--show-current") == "main"
    assert len(asked) == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda repo: commit(repo, "second"),
        lambda repo: run(repo, "branch", "topic/nested"),
        lambda repo: run(repo, "switch", "-q", "-c", "other"),
        lambda repo: run(repo, "config", "remote.origin.url", "https://example.com/a.git"),
        lambda repo: run(repo, "pack-refs", "--all"),
    ],
    ids=["commit", "branch", "switch", "config", "pack-refs"],
)
def test_it_is_asked_again_after_the_repository_changes(
    repo: Path, asked: list[tuple[str, ...]], change: object
) -> None:
    gitinfo.run_git(repo, "rev-parse", "HEAD")
    change(repo)  # type: ignore[operator]
    assert gitinfo.run_git(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "HEAD")
    assert len(asked) == 2


def test_a_worktree_sees_its_own_commits(repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    run(repo, "worktree", "add", "-q", "-b", "side", str(tree))
    before = gitinfo.run_git(tree, "rev-parse", "HEAD")
    commit(tree, "in-the-tree")
    assert gitinfo.run_git(tree, "rev-parse", "HEAD") != before
    assert gitinfo.run_git(repo, "rev-parse", "side") == run(tree, "rev-parse", "HEAD")


def test_uncommitted_files_are_always_looked_at(repo: Path, asked: list[tuple[str, ...]]) -> None:
    assert gitinfo.git_state(repo) == {"branch": "main", "uncommitted": 0}
    (repo / "new.txt").write_text("x")
    assert gitinfo.git_state(repo) == {"branch": "main", "uncommitted": 1}
    assert [a for a in asked if a[0] == "status"] == [("status", "--porcelain")] * 2


def test_warm_asks_ahead_so_later_questions_are_free(
    repo: Path, asked: list[tuple[str, ...]]
) -> None:
    questions = [("branch", "--show-current"), ("rev-parse", "HEAD")]
    gitinfo.warm([(repo, q) for q in questions])
    assert sorted(asked) == sorted(questions)
    for question in questions:
        gitinfo.run_git(repo, *question)
    assert len(asked) == 2


def test_parallel_keeps_the_order() -> None:
    assert gitinfo.parallel(lambda n: n * 2, range(50)) == [n * 2 for n in range(50)]
