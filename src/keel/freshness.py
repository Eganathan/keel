"""Docs that may have gone out of date: watched paths changed in git after the doc was last verified.

A doc item lists `watches` (paths relative to its project's folder) and a `verified_commit`. It is stale when a
commit touching a watched path came after that commit, was never verified, or the commit is no longer known.
Docs with no `watches` are never reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from keel.errors import NotFoundError
from keel.gitinfo import is_repository, run_git, warm
from keel.model import Item
from keel.projects import belongs_to, project_dir, project_paths
from keel.store import Workspace

DOCS = "docs"


@dataclass(frozen=True)
class StaleDoc:
    id: str
    title: str
    project: str
    commits: int
    reason: str

    def to_document(self) -> dict[str, object]:
        return {
            "id": self.id,
            "title": self.title,
            "project": self.project,
            "commits": self.commits,
            "reason": self.reason,
        }


def project_of_item(item: Item, paths: dict[str, str]) -> str | None:
    named = item.fields.get("project")
    if isinstance(named, str) and named in paths:
        return named
    return next((pid for pid in paths if belongs_to(item, pid, paths)), None)


def watches_of(item: Item) -> list[str]:
    value = item.fields.get("watches")
    return [w for w in value if isinstance(w, str) and w.strip()] if isinstance(value, list) else []


def _since(commit: str, watches: list[str]) -> tuple[str, ...]:
    """The git question: how many commits after `commit` touched a watched path."""
    return ("rev-list", "--count", f"{commit}..HEAD", "--", *watches)


def stale_docs(workspace: Workspace, project: str | None = None) -> list[StaleDoc]:
    try:
        docs = workspace.list_items(DOCS, skip_invalid=True)
    except NotFoundError:  # no docs collection in this workspace
        return []
    paths = project_paths(workspace)
    base = project_dir(workspace)
    watched: list[tuple[Item, str, Path, list[str]]] = []
    for item in docs:
        watches = watches_of(item)
        pid = project_of_item(item, paths) if watches else None
        if not watches or pid is None or (project is not None and pid != project):
            continue
        folder = base / paths[pid]
        if is_repository(folder):
            watched.append((item, pid, folder, watches))
    warm(
        (folder, _since(str(item.fields["verified_commit"]), watches))
        for item, _, folder, watches in watched
        if isinstance(item.fields.get("verified_commit"), str) and item.fields["verified_commit"]
    )
    stale: list[StaleDoc] = []
    for item, pid, folder, watches in watched:
        commit = item.fields.get("verified_commit")
        if not isinstance(commit, str) or not commit:
            stale.append(StaleDoc(item.id, item.title, pid, 0, "never verified"))
            continue
        count = run_git(folder, *_since(commit, watches))
        if count is None:
            stale.append(StaleDoc(item.id, item.title, pid, 0, "verified commit not found"))
        elif int(count) > 0:
            stale.append(
                StaleDoc(
                    item.id, item.title, pid, int(count), f"{count} commit(s) touched watched paths"
                )
            )
    return stale
