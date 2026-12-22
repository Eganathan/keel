"""The life of one piece of work, so a session can pick up where the last one stopped.

- `start`: claim it, move it to its first working state, remember (and suggest) the branch.
- `add_note`: append a dated, signed line to the item's notes, which the next session reads first.
- `finish`: record the change in the changelog, walk the item to its final state (every rule checked), release the
  claim and note the commit. All or nothing: a refused move removes the changelog row it wrote.

These are compositions of what the store already does; they add no new way to change an item that the single
tools do not already have. They work on collections that define the work fields (`keel.work.WORK_FIELDS`).
"""

from __future__ import annotations

import datetime
from dataclasses import replace

from keel.errors import ConflictError, KeelError, ValidationError
from keel.gitinfo import head
from keel.model import Collection, Item
from keel.projects import item_folder
from keel.store import Workspace
from keel.work import CLAIM_EXPIRES, CLAIMED_BY, claimed, released, require_fields
from keel.workflow import Workflow

NOTES = "notes"
NOTES_CAP = 4000  # characters kept; the oldest lines fall off first
NOTE_CAP = 2000  # one note; the add_note tool promises this much
CHANGELOG = "changelog"


def suggested_branch(collection_id: str, item_id: str) -> str:
    return f"keel/{collection_id}-{item_id}"[:60]


def _flow(workspace: Workspace, collection: Collection) -> Workflow:
    if not collection.workflow:
        raise ConflictError(
            f"collection {collection.id} has no workflow, so work cannot be started or finished"
        )
    return workspace.get_workflow(collection.workflow)


def _with_field(item: Item, name: str, value: str) -> Item:
    return replace(item, fields={**item.fields, name: value})


def start(
    workspace: Workspace,
    collection: Collection,
    item_id: str,
    *,
    actor: str,
    now: datetime.datetime,
    minutes: int,
    branch: str | None = None,
    to_state: str | None = None,
) -> tuple[Item, str]:
    """Claim the item, move it into work, record the branch. Returns the item and the branch suggested for it.
    Starting work that is already in progress just refreshes the claim, so resuming is safe."""
    require_fields(workspace, collection, CLAIMED_BY, CLAIM_EXPIRES, "branch")
    flow = _flow(workspace, collection)
    item = workspace.get_item(collection.id, item_id)
    current = item.state or flow.initial.id
    finals = {s.id for s in flow.states if s.final}
    if to_state in finals:
        raise ValidationError(f"{to_state} is a final state; start moves work into a working state")
    if current in finals:
        raise ConflictError(
            f"{collection.id}/{item_id} is already finished ({current}); move it back first"
        )
    target = to_state or (flow.next_states(flow.initial.id) or [current])[0]
    if current == flow.initial.id or (to_state and to_state != current):
        item = workspace.move_through(collection.id, item_id, target)
    suggestion = suggested_branch(collection.id, item_id)
    chosen = branch or str(item.fields.get("branch") or suggestion)
    item = claimed(_with_field(item, "branch", chosen), actor, now, minutes)
    return workspace.update_item(item), suggestion


def add_note(
    workspace: Workspace,
    collection: Collection,
    item_id: str,
    *,
    actor: str,
    now: datetime.datetime,
    text: str,
) -> Item:
    """Append `text` as a dated, signed line to the item's notes."""
    require_fields(workspace, collection, NOTES)
    clean = " ".join(text.split())
    if not clean:
        raise ValidationError("a note needs some text")
    # refuse rather than cut: a hand-off that ends mid-sentence is worse than none
    if len(clean) > NOTE_CAP:
        raise ValidationError(
            f"a note holds {NOTE_CAP} characters and this has {len(clean)}; shorten it or add two notes"
        )
    line = f"{now:%Y-%m-%d} {actor}: {clean}"
    item = workspace.get_item(collection.id, item_id)
    lines = [*str(item.fields.get(NOTES) or "").splitlines(), line]
    while len("\n".join(lines)) > NOTES_CAP and len(lines) > 1:
        lines.pop(0)
    return workspace.update_item(_with_field(item, NOTES, "\n".join(lines)))


def last_note(item: Item) -> str | None:
    lines = str(item.fields.get(NOTES) or "").splitlines()
    return lines[-1] if lines else None


def _commit(workspace: Workspace, item: Item) -> str | None:
    """The short HEAD of the repository that holds the item's work, when there is one."""
    return head(item_folder(workspace, item))


def _changelog_row(
    workspace: Workspace,
    collection: Collection,
    item: Item,
    now: datetime.datetime,
    note: str | None,
    sha: str | None,
) -> Item | None:
    """The changelog row for finished work, or None when there is no changelog to put it in."""
    try:
        log = workspace.get_collection(CHANGELOG)
    except KeelError:
        return None
    names = {f.name for f in log.fields}
    link = next(
        (n for n in ("entry" if collection.id == "now" else "todo", "todo") if n in names), None
    )
    fields: dict[str, str | float] = {}
    if link:
        fields[link] = item.id
    project = item.fields.get("project")
    if "project" in names and isinstance(project, str) and project:
        fields["project"] = project
    if "date" in names:
        fields["date"] = f"{now:%Y-%m-%d}"
    detail = (
        f"Done: {item.title}." + (f" {note}" if note else "") + (f" (commit {sha})" if sha else "")
    )
    return Item(
        id=f"{collection.id}-{item.id}"[:60],
        collection=CHANGELOG,
        title=item.title,
        description=detail,
        fields=fields,
    )


def finish(
    workspace: Workspace,
    collection: Collection,
    item_id: str,
    *,
    actor: str,
    now: datetime.datetime,
    note: str | None = None,
    changelog: bool = True,
) -> Item:
    require_fields(workspace, collection, CLAIMED_BY, CLAIM_EXPIRES, NOTES)
    flow = _flow(workspace, collection)
    item = workspace.get_item(collection.id, item_id)
    current = item.state or flow.initial.id
    finals = [s.id for s in flow.states if s.final]
    if current in finals:
        return item  # already finished: repeating it changes nothing
    reachable = [
        f for f in finals if flow.path(current, f)
    ]  # in the order the workflow lists its states
    if not reachable:
        raise ConflictError(
            f"there is no way to finish {collection.id}/{item_id} from {current} in workflow {flow.id}"
        )
    target = reachable[0]  # the first final state: "completed" before "archived"
    sha = _commit(workspace, item)
    row = _changelog_row(workspace, collection, item, now, note, sha) if changelog else None
    created = False
    if row is not None:
        try:
            workspace.get_item(CHANGELOG, row.id)
        except KeelError:
            workspace.add_item(
                row
            )  # first: a rule may need the row to exist before the item can move on
            created = True
    try:
        workspace.move_through(collection.id, item_id, target)
    except KeelError:
        if created and row is not None:
            workspace.delete_item(CHANGELOG, row.id)
        raise
    item = released(workspace.get_item(collection.id, item_id))
    saved = workspace.update_item(item, keep_state=True)
    text = (
        f"{note} (at commit {sha})"
        if note and sha
        else note or (f"Done at commit {sha}" if sha else None)
    )
    if text:
        saved = add_note(workspace, collection, item_id, actor=actor, now=now, text=text)
    return saved
