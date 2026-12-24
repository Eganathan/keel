"""`@backlog:<code>` and `@backlog:"Exact title"`: the owner names a backlog item and a crew job is made of it.

This is the only place such a reference is resolved. The item itself becomes the job; the agents read the copy made
here, not the live item, so a later edit changes nothing in a running job."""

from __future__ import annotations

import datetime
import difflib
import re

from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.model import Item
from keel.store import Workspace

TODOS = "todos"
TAG = "crew"  # a todo with it is a crew job
FINISHED = frozenset({"testing", "done", "dropped", "archived"})
_NAMED = re.compile(r"(?<![\w.@/])@backlog:", re.IGNORECASE)
# a code is read to its end, so a typo never picks the item with the shorter code; a phone or editor may curl quotes
_REFERENCE = re.compile(
    _NAMED.pattern + r'(?:"([^"\n]+)"|\u201c([^\u201d\n]+)\u201d|(\w[\w-]*))', re.IGNORECASE
)
_QUOTES = ('"', "'", "\u201c", "\u201d", "\u2018", "\u2019")
_COPIED = re.compile(r"^## From the backlog: .*\nCode: ([a-z0-9-]+)$", re.MULTILINE)


class Finished(ConflictError):
    """The item that would become the job is finished; it is reopened only if the owner says so."""

    def __init__(self, item: Item) -> None:
        super().__init__(f"{item.id} is {item.state}. Reopen it and start?")
        self.item = item


def reopened(state: str | None) -> str:
    """Where a finished item goes back to; testing has no way straight back to open."""
    return "in-progress" if state == "testing" else "open"


def _listed(items: list[Item]) -> str:
    return "; ".join(f"{item.id} ({item.title})" for item in items)


def _one(every: list[Item], wanted: str) -> Item:
    """The item with this code, else the only one with exactly this title."""
    said = wanted.strip().casefold()
    for item in every:
        if item.id == said:
            return item
    titled = sorted(
        (item for item in every if item.title.strip().casefold() == said), key=lambda i: i.id
    )
    if len(titled) == 1:
        return titled[0]
    if titled:
        raise ConflictError(
            f"several items are titled “{wanted}”: {_listed(titled)}. Use the code of the one you mean"
        )

    def alike(item: Item) -> float:
        return max(
            difflib.SequenceMatcher(None, said, text).ratio()
            for text in (item.id, item.title.casefold())
        )

    nearest = [item for item in sorted(every, key=alike, reverse=True)[:3] if alike(item) >= 0.4]
    hint = (
        f"The nearest: {_listed(nearest)}" if nearest else "An item's page shows its code (its id)"
    )
    raise NotFoundError(f"no backlog item is called “{wanted}”. {hint}")


def _check_finished_typing(text: str) -> None:
    """Refuse a reference left half typed: sent as it is, it would start an agent on the literal words. In the middle
    of a sentence `@backlog:` followed by a space is talk about the feature, and is left alone."""
    for named in _NAMED.finditer(text):
        if _REFERENCE.match(text, named.start()):
            continue
        before, after = text[: named.start()], text[named.end() :]
        if not before.strip() or not after.strip() or after.startswith(_QUOTES):
            raise ValidationError(
                'finish the reference: @backlog:<code> or @backlog:"Exact title", with no space after the colon'
            )


def resolve(ws: Workspace, text: str, reopen: bool = False) -> list[Item]:
    """The items `text` names, in order; the first becomes the job. [] if it names none. Every refusal is raised
    here, before anything is written."""
    _check_finished_typing(text)
    # each match fills one of the three groups
    wanted = ["".join(groups) for groups in _REFERENCE.findall(text)]
    if not wanted:
        return []
    every = ws.list_items(TODOS, skip_invalid=True)
    items = list({item.id: item for item in (_one(every, w) for w in wanted)}.values())
    if job := next((item for item in items if TAG in item.tags), None):
        raise ConflictError(f"{job.id} is already a crew job: open that job in Crew")
    where = {item.id: str(item.fields.get("project") or "") for item in items}
    if len({project for project in where.values() if project}) > 1:
        each = "; ".join(f"{code} is in {project}" for code, project in where.items() if project)
        raise ConflictError(f"one job works in one project, and {each}. Ask for each on its own")
    first = items[0]
    if first.state in FINISHED and not reopen:
        raise Finished(first)
    return items


def copy(items: list[Item], words: str, now: datetime.datetime) -> str:
    """What the job is given: the owner's words, then each item as it is at this moment."""
    parts = [words.strip()]
    for item in items:
        part = (
            f"## From the backlog: {' '.join(item.title.split())}\n"
            f"Code: {item.id}\nCopied: {now:%Y-%m-%d %H:%M}\n\n{item.description.strip()}"
        )
        if acceptance := str(item.masked_fields().get("acceptance") or ""):
            part += f"\n\nAcceptance: {acceptance}"
        parts.append(part.rstrip())
    return "\n\n".join(parts) + "\n"


def codes(request: str) -> list[str]:
    """The items a job's request was copied from."""
    return _COPIED.findall(request)
