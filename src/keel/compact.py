"""Compaction: finished items older than the retention period leave the working set, so lists, searches and agents
read less. Each gets one line in a monthly summary per project (`history/`), and its file is moved, unchanged, to
`archive/`; `--restore` brings it back. An item that something still in the working set points to stays. Nothing is
moved without `--apply`."""

from __future__ import annotations

import argparse
import datetime
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel.errors import ConflictError, NotFoundError
from keel.model import Item
from keel.store import Workspace
from keel.tools import Audit

_MONTH = re.compile(r"\d{4}-\d{2}")
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")


@dataclass(frozen=True)
class Entry:
    collection: str
    item: Item

    @property
    def ref(self) -> str:
        return f"{self.collection}/{self.item.id}"

    @property
    def summary(self) -> str:
        """The summary's file name. An item's own words never shape a path."""
        month = str(self.item.state_since)[:7]
        project = str(self.item.fields.get("project") or "")
        return (
            f"{month if _MONTH.fullmatch(month) else 'undated'}-"
            f"{project if _SLUG.fullmatch(project) else 'hub'}.md"
        )


def _points_at(item: Item) -> set[str]:
    named = {item.parent} if item.parent else set()
    for value in item.fields.values():
        if isinstance(value, str):
            named.add(value)
        elif isinstance(value, list):
            named.update(v for v in value if isinstance(v, str))
    return named


def due(
    workspace: Workspace, days: int | None = None, today: datetime.date | None = None
) -> list[Entry]:
    limit = workspace.retention_days if days is None else days
    cutoff = ((today or datetime.date.today()) - datetime.timedelta(days=limit)).isoformat()
    old: dict[str, Entry] = {}
    everything: list[tuple[str, Item]] = []
    for collection in workspace.list_collections(skip_invalid=True):
        items = workspace.list_items(collection.id, skip_invalid=True)
        everything += [(f"{collection.id}/{i.id}", i) for i in items]
        if not collection.workflow or collection.sensitive:
            continue
        final = {s.id for s in workspace.get_workflow(collection.workflow).states if s.final}
        for item in items:
            if item.state in final and item.state_since and str(item.state_since)[:10] <= cutoff:
                old[f"{collection.id}/{item.id}"] = Entry(collection.id, item)
    while True:  # keep whatever something staying behind still points to
        named: set[str] = set()
        for ref, item in everything:
            if ref not in old:
                named |= _points_at(item)
        needed = [ref for ref, e in old.items() if ref in named or e.item.id in named]
        if not needed:
            return [old[ref] for ref in sorted(old)]
        for ref in needed:
            del old[ref]


def _archived(workspace: Workspace, collection: str, item_id: str) -> Path:
    return workspace.root / "archive" / collection / f"{item_id}.json"


def apply(workspace: Workspace, entries: list[Entry]) -> None:
    audit = Audit(workspace.root / "local" / "audit.jsonl")
    for entry in entries:
        target = _archived(workspace, entry.collection, entry.item.id)
        if target.exists():
            raise ConflictError(f"{entry.ref} is in the archive already")
        summary = workspace.root / "history" / entry.summary
        summary.parent.mkdir(parents=True, exist_ok=True)
        if not summary.exists():
            summary.write_text(
                f"# Finished, {entry.summary.removesuffix('.md')}\n\n", encoding="utf-8"
            )
        with summary.open("a", encoding="utf-8") as handle:
            handle.write(
                f"- {entry.ref}: {' '.join(entry.item.title.split())} "
                f"({entry.item.state} {str(entry.item.state_since)[:10]})\n"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        workspace.item_file(entry.collection, entry.item.id).rename(target)
        audit.record("compact", True, entry.collection, entry.item.id, "cli")


def restore(workspace: Workspace, ref: str) -> None:
    collection, _, item_id = ref.partition("/")
    workspace.get_collection(collection)
    target = workspace.item_file(collection, item_id)  # checks the id
    source = _archived(workspace, collection, item_id)
    if not source.is_file():
        raise NotFoundError(f"{ref} is not in the archive")
    if target.exists():
        raise ConflictError(f"{ref} exists again; nothing was changed")
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    for summary in (workspace.root / "history").glob("*.md"):
        lines = summary.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if not line.startswith(f"- {ref}: ")]
        if len(kept) != len(lines):
            summary.write_text("".join(kept), encoding="utf-8")


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    compact = commands.add_parser(
        "compact",
        parents=parents,
        help="move old finished items to an archive, with a monthly summary (a dry run without --apply)",
    )
    compact.add_argument(
        "--days", type=int, help="finished more than this many days ago (default: retention)"
    )
    compact.add_argument("--apply", action="store_true", help="move them")
    compact.add_argument("--restore", metavar="COLLECTION/ID", help="bring one back")


def run(args: argparse.Namespace, workspace: Callable[[], Workspace]) -> int:
    ws = workspace()
    if args.restore:
        restore(ws, args.restore)
        print(f"{args.restore}: restored.")
        return 0
    entries = due(ws, args.days)
    for entry in entries:
        print(
            f"{entry.ref}: {entry.item.title} ({entry.item.state} {str(entry.item.state_since)[:10]})"
        )
    if not entries:
        print("Nothing is old enough to compact.")
    elif args.apply:
        apply(ws, entries)
        print(f"Moved {len(entries)} to archive/, summarised in history/.")
    else:
        print(f"{len(entries)} would move to the archive. Add --apply to do it.")
    return 0
