"""Real git in temporary folders, for the tests of where a workspace lives and how it syncs.

`git_identity` gives git a name to commit as and hides the machine's own git settings. A bare folder stands in for a
remote, so nothing here goes near a network."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from keel import roles
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.com")
    yield


def run(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def make_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    run(folder, "init", "-q", "-b", "main")
    (folder / "main.go").write_text("package main\n")
    run(folder, "add", ".")
    run(folder, "commit", "-q", "-m", "first")
    return folder


def make_project(root: Path, name: str = "app") -> tuple[Path, Workspace]:
    project = make_repo(root / name)
    workspace = Workspace.init(project / ".keel", "App")
    install_tracker(workspace)
    return project, workspace


def make_bare(folder: Path) -> Path:
    run(folder.parent, "init", "-q", "--bare", "-b", "main", str(folder))
    return folder


def title_of(prompt: str) -> str:
    """The crew role a prompt was written for ("" for a plain task)."""
    return next((r.title for r in roles.ROLES.values() if roles.heading(r) in prompt), "")
