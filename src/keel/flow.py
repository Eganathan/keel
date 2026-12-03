"""The flow of work: finished entries leave `now` and become changelog rows, so `now` never bloats.

An entry in a final stage (Completed or Archived) whose stage began more than the retention period ago
(`retention_days` of the workspace, default 90, or `days` when given) overflows. Entries in any other stage
never do, however old: an entry on hold or in planning is still wanted. Nothing is lost: the changelog row
keeps the title, the full description, the date, type, project and release. If a changelog row already
names the entry (its `entry` field), that row is the record and no second one is made.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, replace
from typing import Any

from keel.errors import NotFoundError
from keel.model import Item
from keel.store import Workspace

NOW = "now"
CHANGELOG = "changelog"
STATUS_OF = {"completed": "live", "archived": "archived"}


@dataclass
class OverflowReport:
    days: int
    would_move: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    rows_created: list[str] = field(default_factory=list)
    kept_for_children: list[str] = field(default_factory=list)
    due: list[dict[str, str]] = field(default_factory=list)

    def to_document(self) -> dict[str, Any]:
        return {
            "days": self.days,
            "due": self.due,
            "would_move": self.would_move,
            "moved": self.moved,
            "rows_created": self.rows_created,
            "kept_for_children": self.kept_for_children,
        }


def _row_id(workspace: Workspace, wanted: str) -> str:
    taken = {i.id for i in workspace.list_items(CHANGELOG)}
    candidate = wanted
    while candidate in taken:
        candidate = f"{candidate}-log"
    return candidate


def _row_for(entry: Item) -> Item:
    values = entry.fields
    fields: dict[str, Any] = {"entry": entry.id}
    if entry.state_since:
        fields["date"] = entry.state_since
    fields["type"] = values.get("kind") or "chore"
    for source, target in (
        ("project", "project"),
        ("release", "version"),
        ("todo", "todo"),
        ("plan", "plan"),
        ("priority", "priority"),
    ):
        if values.get(source):
            fields[target] = values[source]
    return Item(
        id=entry.id,
        collection=CHANGELOG,
        title=entry.title,
        description=entry.description,
        fields=fields,
        state=STATUS_OF[entry.state or "completed"],
        state_since=entry.state_since,
    )


def overflow(
    workspace: Workspace,
    *,
    days: int | None = None,
    apply: bool = False,
    today: datetime.date | None = None,
) -> OverflowReport:
    limit = workspace.retention_days if days is None else days
    report = OverflowReport(days=limit)
    cutoff = (today or datetime.date.today()) - datetime.timedelta(days=limit)
    try:
        workflow = workspace.get_workflow("work")
        entries = workspace.list_items(NOW)
    except NotFoundError:
        return report
    final = {s.id for s in workflow.states if s.final}
    old = {
        e.id: e
        for e in entries
        if e.state in final
        and e.state_since is not None
        and datetime.date.fromisoformat(e.state_since) < cutoff
    }
    children: dict[str, list[str]] = {}
    for entry in entries:
        if entry.parent:
            children.setdefault(entry.parent, []).append(entry.id)

    def movable(entry_id: str) -> bool:  # a parent goes only with all its sub-items
        return all(child in old and movable(child) for child in children.get(entry_id, []))

    order: list[str] = []

    def collect(entry_id: str) -> None:
        for child in sorted(children.get(entry_id, [])):
            collect(child)
        order.append(entry_id)

    for entry_id in sorted(old):
        if old[entry_id].parent in old and movable(old[entry_id].parent or ""):
            continue  # reached through its parent
        if movable(entry_id):
            collect(entry_id)
        else:
            report.kept_for_children.append(entry_id)
    report.would_move = list(dict.fromkeys(order))
    report.due = [
        {
            "id": i,
            "title": old[i].title,
            "state": old[i].state or "",
            "since": old[i].state_since or "",
        }
        for i in report.would_move
    ]
    if not apply:
        return report

    row_of = {
        str(i.fields["entry"]): i.id
        for i in workspace.list_items(CHANGELOG)
        if i.fields.get("entry")
    }
    for entry_id in reversed(
        report.would_move
    ):  # parents first, so a sub-item's row can point at its parent's
        if entry_id in row_of:
            continue
        entry = old[entry_id]
        row = _row_for(entry)
        parent = row_of.get(entry.parent) if entry.parent else None
        row = replace(row, id=_row_id(workspace, row.id), parent=parent)
        workspace.add_item(row, keep_state=True)
        row_of[entry_id] = row.id
        report.rows_created.append(row.id)
    for entry_id in report.would_move:  # sub-items first
        workspace.delete_item(NOW, entry_id)
        report.moved.append(entry_id)
    return report
