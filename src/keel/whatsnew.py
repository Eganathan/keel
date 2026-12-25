"""What changed in Keel since this machine last saw it, for the briefing after an upgrade.

The notes come from the changelog, which ships inside the package, so there is nothing separate to maintain: a
release's bullets are its notes. The version last shown is kept per machine in `local/keel-seen.json` (git-ignored).
A brand-new workspace is not told what is new in the Keel it was just made with. A workspace that existed before
this record did is treated as having seen 0.1.0a1, the last release without one.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any

from keel import __version__
from keel.store import Workspace, _write_json

SEEN = Path("local") / "keel-seen.json"
BASELINE = "0.1.0a1"  # the last release that did not record what it had shown
NOTE_CHARS = 220
MAX_NOTES = 8

_HEADING = re.compile(r"^## \[(?P<version>[^\]]+)\]", re.M)


@cache
def changelog_text() -> str:
    """The packaged changelog when installed, otherwise the repository's (development); empty if neither."""
    packaged = Path(__file__).parent / "_changelog.md"
    if packaged.is_file():
        return packaged.read_text(encoding="utf-8")
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "CHANGELOG.md"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    return ""


def _short(bullet: str) -> str:
    text = re.sub(r"\s+", " ", bullet).strip()
    cut = re.search(r"\.(?: |$)", text)
    if cut and cut.end() <= NOTE_CHARS:
        return text[: cut.start() + 1]
    return text if len(text) <= NOTE_CHARS else text[: NOTE_CHARS - 1].rstrip() + "…"


def releases(text: str | None = None) -> list[tuple[str, list[str]]]:
    """Released versions, newest first, each with a one-sentence note per changelog bullet. `Unreleased` is left out."""
    source = changelog_text() if text is None else text
    heads = list(_HEADING.finditer(source))
    found = []
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(source)
        bullets = re.findall(r"^- (.+(?:\n  .+)*)", source[head.end() : end], re.M)
        found.append((head["version"], [_short(b) for b in bullets]))
    return found


def notes_between(seen: str, current: str, text: str | None = None) -> list[str]:
    """The notes of every release after `seen`, up to and including `current` (newest first)."""
    listed = releases(text)
    names = [version for version, _ in listed]
    if current not in names:
        return []
    span = listed[names.index(current) : names.index(seen) if seen in names else len(names)]
    if len(span) == 1:
        return span[0][1]
    return [f"{version}: {note}" for version, notes in span for note in notes]


def begin(workspace: Workspace) -> None:
    """A workspace made by this Keel has nothing to catch up on."""
    _write_json(workspace.root / SEEN, {"version": __version__})


def last_seen(workspace: Workspace) -> str | None:
    try:
        version = json.loads((workspace.root / SEEN).read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) else None


def _has_work(workspace: Workspace) -> bool:
    return any(
        workspace.list_items(c.id, skip_invalid=True)
        for c in workspace.list_collections(skip_invalid=True)
    )


def news_since(workspace: Workspace | None, since: str | None = None) -> dict[str, Any]:
    """The notes from `since` (default: what this machine last saw, else the baseline) to this Keel, unrecorded."""
    start = since or (last_seen(workspace) if workspace else None) or BASELINE
    return {"from": start, "to": __version__, "notes": notes_between(start, __version__)}


def whats_new(workspace: Workspace, *, record: bool = True) -> dict[str, Any] | None:
    """The notes for this machine to see once after an upgrade, or None. With `record`, remembers that they were shown."""
    seen = last_seen(workspace)
    if seen == __version__:
        return None
    first_look = seen is None
    shown = None
    if not (first_look and not _has_work(workspace)):
        notes = notes_between(seen or BASELINE, __version__)
        if notes:
            shown = {
                "from": seen or BASELINE,
                "to": __version__,
                "notes": notes[:MAX_NOTES],
                "more": max(0, len(notes) - MAX_NOTES),
            }
    if record:
        _write_json(workspace.root / SEEN, {"version": __version__})
    return shown
