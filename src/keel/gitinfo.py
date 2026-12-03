"""Small, read-only questions to git about a folder. Every failure (no git, not a repository, timeout) is None."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def run_git(folder: Path, *args: str) -> str | None:
    """The trimmed output of `git -C folder args`, or None when it fails."""
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def is_repository(folder: Path) -> bool:
    return (folder / ".git").exists()


def head(folder: Path) -> str | None:
    """The short id of the commit checked out in `folder`, when `folder` is itself a repository."""
    return run_git(folder, "rev-parse", "--short", "HEAD") if is_repository(folder) else None


def git_state(folder: Path) -> dict[str, Any] | None:
    """Branch and number of uncommitted files of a folder that is itself a git repository."""
    if not is_repository(folder):
        return None
    branch = run_git(folder, "branch", "--show-current")
    changes = run_git(folder, "status", "--porcelain")
    if branch is None or changes is None:
        return None
    return {"branch": branch, "uncommitted": len([line for line in changes.splitlines() if line])}
