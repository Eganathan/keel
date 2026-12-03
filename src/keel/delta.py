"""What changed since an agent last looked: the second half of keeping the session-start briefing cheap.

A snapshot (id, state and title of every tracked item in scope) is kept per client and scope in
`local/briefing-seen.json`, which is git-ignored and never leaves the machine. `since_last` compares the workspace
with the snapshot, returns the changes as lines, and records the new snapshot. Titles of items in a sensitive
collection are not kept and never shown, as in the briefing. A missing or damaged record is a first look, not an
error: a session must never be blocked by it.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel.projects import belongs_to, project_paths
from keel.store import Workspace, _write_json

SEEN = Path("local") / "briefing-seen.json"
MAX_LINES = 12


@dataclass
class Changes:
    new: list[tuple[str, str, str]] = field(default_factory=list)  # key, state, title
    moved: list[tuple[str, str, str]] = field(default_factory=list)  # key, old state, new state
    gone: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.new or self.moved or self.gone)


def take_snapshot(workspace: Workspace, project: str | None) -> dict[str, Any]:
    paths = project_paths(workspace)
    items: dict[str, dict[str, str]] = {}
    for collection in workspace.list_collections(skip_invalid=True):
        if not collection.workflow:
            continue
        for item in workspace.list_items(collection.id, skip_invalid=True):
            if project is not None and not belongs_to(item, project, paths):
                continue
            items[f"{collection.id}/{item.id}"] = {
                "state": item.state or "",
                "title": "" if collection.sensitive else item.title,
            }
    return {"time": datetime.datetime.now().isoformat(timespec="minutes"), "items": items}


def diff(old: dict[str, Any], new: dict[str, Any]) -> Changes:
    before, after = old.get("items", {}), new.get("items", {})
    changes = Changes()
    for key, entry in after.items():
        if key not in before:
            changes.new.append((key, entry["state"], entry["title"]))
        elif before[key]["state"] != entry["state"]:
            changes.moved.append((key, before[key]["state"], entry["state"]))
    changes.gone = [key for key in before if key not in after]
    return changes


def changes_lines(changes: Changes, since: str) -> list[str]:
    if changes.empty:
        return [f"Nothing changed since your last session ({since})."]
    rows = [f"new: {key} [{state}] {title}".rstrip() for key, state, title in changes.new]
    rows += [f"moved: {key}: {old} → {new}" for key, old, new in changes.moved]
    rows += [f"gone: {key}" for key in changes.gone]
    shown = rows[:MAX_LINES]
    lines = [f"Changes since your last session ({since}):", *[f"  {r}" for r in shown]]
    if len(rows) > len(shown):
        lines.append(f"  ... {len(rows) - len(shown)} more")
    return lines


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def since_last(workspace: Workspace, project: str | None, client: str) -> list[str]:
    """The changes since `client` last looked at this scope (empty on the first look), then record this look."""
    path = workspace.root / SEEN
    key = f"{client}:{project or 'all'}"
    record = _load(path)
    old = record.get(key)
    new = take_snapshot(workspace, project)
    lines: list[str] = []
    if isinstance(old, dict) and isinstance(old.get("items"), dict):
        lines = changes_lines(diff(old, new), str(old.get("time", "earlier")))
    record[key] = new
    _write_json(path, record)
    return lines
