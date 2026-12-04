"""Work and git, side by side: is the branch an item names alive, ahead, merged, or forgotten?

Everything here only reads git and fails soft (no git, no repository, no branch: nothing to say). It answers three
questions about an unfinished item that records a `branch`:

- how far is the branch ahead of the default branch, and how many commits mention the item's id;
- has the branch been merged while the item is still open (the item was probably forgotten);
- has the item sat in a working state for `STALE_DAYS` with no commit since (it was probably dropped).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

from keel.gitinfo import is_repository, run_git
from keel.model import Item
from keel.projects import project_dir, project_paths
from keel.store import Workspace

STALE_DAYS = 14
DEFAULT_BRANCHES = ("main", "master")


@dataclass(frozen=True)
class Activity:
    branch: str
    base: str | None  # the branch it is compared with
    exists: bool
    ahead: int = 0
    merged: bool = False
    mentions: int = 0
    last_commit: datetime.date | None = None


def item_folder(workspace: Workspace, item: Item) -> Path:
    """The folder whose repository holds the item's work: its project's folder, else the workspace's own."""
    base = project_dir(workspace)
    folder = project_paths(workspace).get(str(item.fields.get("project") or ""))
    return base / folder if folder else base


def _base(folder: Path) -> str | None:
    return next(
        (
            b
            for b in DEFAULT_BRANCHES
            if run_git(folder, "rev-parse", "--verify", "-q", b) is not None
        ),
        None,
    )


def _mention_pattern(item_id: str) -> str:
    """An extended regex for the id as a whole word (ids are letters, digits and hyphens)."""
    return f"(^|[^a-z0-9-]){item_id}($|[^a-z0-9-])"


def activity(folder: Path, branch: str, item_id: str) -> Activity | None:
    """What git says about `branch` in `folder`, or None when `folder` is not a repository."""
    if not is_repository(folder):
        return None
    base = _base(folder)
    tip = run_git(folder, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")
    if tip is None:
        return Activity(branch, base, exists=False)
    mentioned = run_git(
        folder,
        "log",
        branch,
        "-n",
        "200",
        "--extended-regexp",
        f"--grep={_mention_pattern(item_id)}",
        "--format=%h",
    )
    mentions = len(mentioned.splitlines()) if mentioned else 0
    stamp = run_git(folder, "log", "-1", "--format=%cs", branch)
    last = datetime.date.fromisoformat(stamp) if stamp else None
    if base is None or branch == base:
        return Activity(branch, base, True, mentions=mentions, last_commit=last)
    ahead = int(run_git(folder, "rev-list", "--count", f"{base}..{branch}") or 0)
    merged = False
    if ahead == 0 and run_git(folder, "merge-base", "--is-ancestor", branch, base) is not None:
        on_main_line = tip in (run_git(folder, "rev-list", "--first-parent", base) or "").split()
        # merged work: a merge commit brought the tip in, or (fast-forward) commits name the item
        merged = (not on_main_line) or mentions > 0
    return Activity(branch, base, True, ahead, merged, mentions, last)


def describe(found: Activity, state: str, item_id: str) -> str:
    if not found.exists:
        return f"branch {found.branch}: not created yet"
    if found.merged:
        return f"branch {found.branch}: merged into {found.base}, but the item is still in {state}"
    base = f" of {found.base}" if found.base else ""
    text = f"branch {found.branch}: {found.ahead} commits ahead{base}"
    return text + (f", {found.mentions} mentioning {item_id}" if found.mentions else "")


def link_problems(workspace: Workspace, now: datetime.datetime) -> list[str]:
    """Unfinished work whose git state says something is off, each ending with what to do."""
    problems: list[str] = []
    for collection in workspace.list_collections(skip_invalid=True):
        if not collection.workflow or collection.sensitive:
            continue
        flow = workspace.get_workflow(collection.workflow)
        working = {s.id for s in flow.states if not s.initial and not s.final}
        for item in workspace.list_items(collection.id, skip_invalid=True):
            branch = item.fields.get("branch")
            if item.state not in working or not isinstance(branch, str) or not branch:
                continue
            found = activity(item_folder(workspace, item), branch, item.id)
            if found is None:
                continue  # not a repository: nothing to compare with
            label = f"{collection.id}/{item.id}"
            if found.merged:
                problems.append(
                    f"{label}: branch {branch} is merged into {found.base} but the item is still in "
                    f"{item.state}; close it with: keel done {collection.id} {item.id}"
                )
            elif item.state_since:
                days = (now.date() - datetime.date.fromisoformat(item.state_since)).days
                quiet = (
                    found.last_commit is None or (now.date() - found.last_commit).days >= STALE_DAYS
                )
                if days >= STALE_DAYS and quiet:
                    problems.append(
                        f"{label}: in {item.state} for {days} days with no commits on {branch} in that time; "
                        f'finish it, put it on hold, or note why: keel note {collection.id} {item.id} "..."'
                    )
    return problems
