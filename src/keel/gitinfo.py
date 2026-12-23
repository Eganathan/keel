"""Small, read-only questions to git about a folder. Every failure (no git, not a repository, timeout) is None.

Starting git is slow (tens of milliseconds) and a workspace with many projects asks hundreds of questions, so an
answer that depends only on the repository's refs and settings is remembered until one of those files changes,
and `warm` and `parallel` ask several at once. What depends on the working files (`status`) is always asked."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TypeVar

SECONDS = 5
AT_ONCE = 8
KEEP = 4000  # remembered answers
_REMEMBERED = {"branch", "config", "log", "merge-base", "rev-list", "rev-parse"}

_Stamp = tuple[tuple[str, int, int, int], ...]
_answers: dict[tuple[str, tuple[str, ...]], tuple[_Stamp, str | None]] = {}

T = TypeVar("T")
R = TypeVar("R")


def _stamp(folder: Path) -> _Stamp | None:
    """What the repository's refs and settings look like on disk; None when `folder` is not a repository."""
    gitdir = folder / ".git"
    try:
        if gitdir.is_file():  # a worktree or a submodule points elsewhere
            text = gitdir.read_text(encoding="utf-8").strip()
            if not text.startswith("gitdir: "):
                return None
            gitdir = folder / text.removeprefix("gitdir: ")
        common = gitdir
        if (gitdir / "commondir").is_file():
            common = gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    files = [gitdir / "HEAD", common / "config", common / "packed-refs"]
    files.append(common / "reftable" / "tables.list")
    for root, _, names in os.walk(common / "refs"):
        files.extend(Path(root) / name for name in names)
    marks = []
    for file in files:
        try:
            found = file.stat()
        except OSError:
            continue
        marks.append((str(file), found.st_mtime_ns, found.st_size, found.st_ino))
    return tuple(marks) or None


def run_git(folder: Path, *args: str) -> str | None:
    """The trimmed output of `git -C folder args`, or None when it fails."""
    stamp = _stamp(folder) if args and args[0] in _REMEMBERED else None
    key = (str(folder), args)
    if stamp is not None:
        known = _answers.get(key)
        if known is not None and known[0] == stamp:
            return known[1]
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *args],
            capture_output=True,
            text=True,
            timeout=SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None  # not remembered: it may work next time
    answer = done.stdout.strip() if done.returncode == 0 else None
    if stamp is not None:
        if len(_answers) >= KEEP:
            _answers.clear()
        _answers[key] = (stamp, answer)
    return answer


def parallel(function: Callable[[T], R], items: Iterable[T]) -> list[R]:
    """`[function(item) for item in items]`, several at a time, for functions that wait on git."""
    todo = list(items)
    if len(todo) < 2:
        return [function(item) for item in todo]
    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        return list(pool.map(function, todo))


def warm(questions: Iterable[tuple[Path, tuple[str, ...]]]) -> None:
    """Ask several questions at once, so the `run_git` calls that follow answer from memory."""
    parallel(lambda question: run_git(question[0], *question[1]), questions)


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
