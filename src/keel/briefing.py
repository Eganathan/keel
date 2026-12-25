"""The briefing: what is in flight, for the whole workspace or one project. The first thing an agent should read.

Built only from workflow states: an item in a state that is neither initial nor final is in flight; one in the
initial state is open; one in a final state is done. Titles of items in a `sensitive` collection are never listed.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from keel import issues, pulls
from keel.discover import discover
from keel.doctor import diagnose
from keel.errors import NotFoundError
from keel.flow import overflow
from keel.freshness import DOCS, stale_docs
from keel.gitinfo import git_state, parallel
from keel.gitlinks import activity, describe
from keel.lifecycle import last_note
from keel.model import Collection, Item
from keel.projects import (
    belongs_to,
    is_assigned,
    item_folder,
    project_dir,
    project_ids,
    project_paths,
)
from keel.quicklinks import briefing_lines
from keel.store import Workspace
from keel.work import live_claim
from keel.workflow import Workflow

IN_FLIGHT_CAP = 10
OPEN_CAP = 3  # open items named per state: the count says the rest, and list_items has them


def _kind(workflow: Workflow, state: str) -> str:
    for candidate in workflow.states:
        if candidate.id == state:
            if candidate.initial:
                return "open"
            return "done" if candidate.final else "in-flight"
    return "in-flight"


def _no_git(_: Item) -> str | None:
    return None


def _listed(
    item: Item, now: datetime.datetime, git: Callable[[Item], str | None]
) -> dict[str, str]:
    row = {"id": item.id, "title": item.title}
    held = live_claim(item, now)
    if held is not None:
        row["claimed_by"] = held[0]
    note = last_note(item)
    if note:
        row["note"] = note[:100]
    linked = git(item)
    if linked:
        row["git"] = linked
    return row


def _collection_section(
    collection: Collection,
    workflow: Workflow,
    items: list[Item],
    unassigned: int | None,
    now: datetime.datetime,
    git: Callable[[Item], str | None],
) -> dict[str, Any]:
    states: list[dict[str, Any]] = []
    for state in workflow.states:
        here = [i for i in items if i.state == state.id]
        kind = _kind(workflow, state.id)
        if not here and kind != "open":
            continue
        entry: dict[str, Any] = {
            "state": state.id,
            "title": state.title,
            "kind": kind,
            "count": len(here),
        }
        cap = {"in-flight": IN_FLIGHT_CAP, "open": OPEN_CAP, "done": 0}[kind]
        if cap and not collection.sensitive:
            entry["items"] = [
                _listed(i, now, git) if kind == "in-flight" else _listed(i, now, _no_git)
                for i in here[:cap]
            ]
        states.append(entry)
    section: dict[str, Any] = {
        "collection": collection.id,
        "title": collection.title,
        "states": states,
    }
    if unassigned:
        section["unassigned"] = unassigned
    return section


def without_docs(workspace: Workspace, project: str | None, paths: dict[str, str]) -> list[str]:
    """Projects that have no docs yet. Not something waiting: docs are written as work teaches something."""
    base = project_dir(workspace)
    try:
        docs = workspace.list_items(DOCS, skip_invalid=True)
    except NotFoundError:  # no docs collection in this workspace
        docs = []
    return [
        pid
        for pid, folder in paths.items()
        if (project is None or pid == project)
        and (base / folder).is_dir()
        and not any(belongs_to(d, pid, paths) for d in docs)
    ]


def onboarding(workspace: Workspace, project: str | None, paths: dict[str, str]) -> dict[str, Any]:
    """What is waiting to be done: folders not yet registered and docs gone stale."""
    unregistered = (
        []
        if project is not None
        else [{"path": c.path, "stack": c.stack} for c in discover(workspace) if not c.registered]
    )
    stale = [s.to_document() for s in stale_docs(workspace, project)]
    if not (unregistered or stale):
        return {}
    return {
        "unregistered": unregistered[:IN_FLIGHT_CAP],
        "stale_docs": stale[:IN_FLIGHT_CAP],
        "stale_total": len(stale),
    }


def _waiting(
    workspace: Workspace, project: str | None, paths: dict[str, str], workflows: dict[str, Workflow]
) -> list[dict[str, str]]:
    """Unfinished work that waits on a person: assigned to `human`, or blocked on something. Agents should not
    start the first kind, and the user is the one who can unblock the second."""
    rows: list[dict[str, str]] = []
    for collection in workspace.list_collections(skip_invalid=True):
        names = {f.name for f in collection.fields}
        workflow = workflows.get(collection.workflow) if collection.workflow else None
        if workflow is None or not names & {"assignee", "blocked_on"}:
            continue
        for item in workspace.list_items(collection.id, skip_invalid=True):
            if _kind(workflow, item.state or workflow.initial.id) == "done":
                continue
            if project is not None and not belongs_to(item, project, paths):
                continue
            blocked = str(item.fields.get("blocked_on") or "")
            if item.fields.get("assignee") == "human":
                why = "for you"
            elif blocked:
                why = f"blocked on {blocked}"
            else:
                continue
            title = "" if collection.sensitive else item.title
            rows.append({"collection": collection.id, "id": item.id, "title": title, "why": why})
    return rows[:IN_FLIGHT_CAP]


def project_counts(workspace: Workspace) -> dict[str, dict[str, int]]:
    """For each project, the items in flight and open. Cheap: the web page asks for it on every change."""
    paths = project_paths(workspace)
    workflows = {w.id: w for w in workspace.list_workflows()}
    summary: dict[str, dict[str, int]] = {
        pid: {"in_flight": 0, "open": 0} for pid in project_ids(workspace)
    }
    for collection in workspace.list_collections(skip_invalid=True):
        workflow = workflows.get(collection.workflow) if collection.workflow else None
        if workflow is None:
            continue
        for item in workspace.list_items(collection.id, skip_invalid=True):
            kind = _kind(workflow, item.state or workflow.initial.id)
            if kind not in {"in-flight", "open"}:
                continue
            for pid in summary:
                if belongs_to(item, pid, paths):
                    summary[pid]["in_flight" if kind == "in-flight" else "open"] += 1
    return summary


def briefing(
    workspace: Workspace,
    project: str | None = None,
    *,
    inferred: bool = False,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    """The briefing for `project`, or for the whole workspace when it is None. `project` must exist."""
    now = now or datetime.datetime.now(datetime.UTC)
    paths = project_paths(workspace)
    workflows = {w.id: w for w in workspace.list_workflows()}
    sections: list[dict[str, Any]] = []

    def git_of(item: Item) -> str | None:
        """What git says about an in-flight item's branch, when it records one."""
        branch = item.fields.get("branch")
        if not isinstance(branch, str) or not branch:
            return None
        found = activity(item_folder(workspace, item), branch, item.id)
        return describe(found, item.state or "", item.id) if found else None

    summary = project_counts(workspace)
    for collection in workspace.list_collections(skip_invalid=True):
        workflow = workflows.get(collection.workflow) if collection.workflow else None
        if workflow is None:
            continue
        items = workspace.list_items(collection.id, skip_invalid=True)
        scoped = items
        unassigned: int | None = None
        if project is not None:
            scoped = [i for i in items if belongs_to(i, project, paths)]
            if any(f.name == "project" for f in collection.fields):
                unassigned = sum(1 for i in items if not is_assigned(i, paths))
        sections.append(_collection_section(collection, workflow, scoped, unassigned, now, git_of))
    pending = onboarding(workspace, project, paths)
    waiting = _waiting(workspace, project, paths, workflows)
    report = diagnose(workspace.root)
    result: dict[str, Any] = {
        "workspace": workspace.config["name"],
        "scope": {"project": project, "inferred": inferred},
        "collections": sections,
        "health": {"errors": report.errors, "warnings": report.warnings},
    }
    if pending:
        result["onboarding"] = pending
    if waiting:
        result["waiting"] = waiting
    due = len(overflow(workspace).would_move)
    if due:
        result["housekeeping"] = {
            "overflow_due": due,
            "retention_days": workspace.retention_days,
            "next": "finished work in Now is older than the retention period: show overflow_due to the "
            "user and, if they agree, call overflow",
        }
    if project is None:
        open_there = [issues.summary(issues.current(workspace, seconds=5))]
        open_there.append(pulls.summary(pulls.current(workspace, seconds=5)))
        if line := ". ".join(filter(None, open_there)):
            result["github"] = line
    reference = briefing_lines(workspace)
    if reference:
        result["reference"] = reference
    if summary:
        base = project_dir(workspace)
        rows: list[dict[str, Any]] = []
        known = [pid for pid in summary if pid in paths]
        states = dict(
            zip(known, parallel(lambda pid: git_state(base / paths[pid]), known), strict=True)
        )
        for pid, counts in summary.items():
            row: dict[str, Any] = {"project": pid, **counts}
            state = states.get(pid)
            if state is not None:
                row["git"] = state
            rows.append(row)
        result["projects"] = rows
    return result
