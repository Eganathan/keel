"""The fields that make a collection hold *work*: who owns it, what blocks it, who has claimed it, how it is
verified, which branch it lives on and the notes for the next session.

They are ordinary collection fields, defined by the presets (`WORK_FIELDS`), so a team can rename or drop them; the
behaviours in this module work only on collections that define the fields they use and say so when one does not.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from keel.errors import ConflictError
from keel.model import Collection, FieldDef, Item
from keel.store import Workspace

WORK_FIELDS: tuple[FieldDef, ...] = (
    FieldDef(
        "assignee", "text", "Assignee"
    ),  # human, agent, or a name; `human` means only a person can do it
    FieldDef("blocked_on", "text", "Blocked on"),
    FieldDef("claimed_by", "text", "Claimed by"),
    FieldDef("claim_expires", "text", "Claim expires"),
    FieldDef("acceptance", "text", "Acceptance criteria"),
    FieldDef("verify", "text", "Verify command"),
    FieldDef("verified_commit", "text", "Verified at commit"),
    FieldDef("verify_result", "text", "Verification result"),
    FieldDef("branch", "text", "Branch"),
    FieldDef("notes", "text", "Notes"),
)
WORK_COLLECTIONS = ("todos", "now")  # the collections the presets give the work fields


def ensure_work_fields(workspace: Workspace) -> dict[str, list[str]]:
    """Add the work fields the work collections of this workspace lack. Never changes or removes a field or an
    item. Returns the fields added, by collection (empty when there was nothing to add). `keel upgrade` calls this,
    so a workspace made before the fields existed gains them."""
    added: dict[str, list[str]] = {}
    for collection in workspace.list_collections(skip_invalid=True):
        if collection.id in WORK_COLLECTIONS and collection.workflow:
            new = workspace.add_missing_fields(collection.id, WORK_FIELDS)
            if new:
                added[collection.id] = new
    return added


def require_fields(workspace: Workspace, collection: Collection, *names: str) -> None:
    """Make sure `collection` has every field named. A missing work field (notes, claim, branch, ...) is added to
    the collection, since an optional text field changes nothing that exists; anything else cannot be invented, so
    it is refused with the way to add it."""
    have = {f.name for f in collection.fields}
    missing = [n for n in names if n not in have]
    if not missing:
        return
    known = [f for f in WORK_FIELDS if f.name in missing]
    unknown = [n for n in missing if n not in {f.name for f in known}]
    if unknown:
        raise ConflictError(
            f"collection {collection.id} has no {', '.join(unknown)} field: add it to "
            f"collections/{collection.id}/collection.json in the workspace"
        )
    workspace.add_missing_fields(collection.id, known)


# -- claims ------------------------------------------------------------------------------------------------------

DEFAULT_CLAIM_MINUTES = 240
CLAIMED_BY, CLAIM_EXPIRES = "claimed_by", "claim_expires"


def live_holder(
    fields: Mapping[str, Any], now: datetime.datetime
) -> tuple[str, datetime.datetime] | None:
    """(holder, expires) from an item's fields while the claim has not run out; otherwise None."""
    holder = fields.get(CLAIMED_BY)
    expires = fields.get(CLAIM_EXPIRES)
    if not holder or not isinstance(expires, str):
        return None
    try:
        until = datetime.datetime.fromisoformat(expires)
    except ValueError:
        return None
    if until.tzinfo is None:
        until = until.replace(tzinfo=datetime.UTC)
    return (str(holder), until) if until > now else None


def live_claim(item: Item, now: datetime.datetime) -> tuple[str, datetime.datetime] | None:
    return live_holder(item.fields, now)


_UNNAMED = re.compile(r"^(cli|hook|mcp(-\d+)?)$")


def same_actor(holder: str, actor: str) -> bool:
    """Whether `holder` and `actor` are one session. Sessions that named themselves (`KEEL_ACTOR`) are told apart by
    name. One that did not reaches Keel as `mcp-<pid>` through the server and as `cli` through its shell, which are
    the same agent, so two unnamed actors never block each other."""
    return holder == actor or bool(_UNNAMED.match(holder) and _UNNAMED.match(actor))


def claim_conflict(item: Item, actor: str, now: datetime.datetime) -> ConflictError | None:
    """An error to raise when someone other than `actor` holds a live claim on `item`; None when it is free."""
    held = live_claim(item, now)
    if held is None or same_actor(held[0], actor):
        return None
    holder, until = held
    return ConflictError(
        f"{item.collection}/{item.id} is claimed by {holder} until {until:%Y-%m-%d %H:%M} UTC: ask them, wait, "
        "or pass force to take it over",
        code="claimed",
        detail={"claimed_by": holder, "until": until.isoformat(timespec="minutes")},
    )


def claimed(item: Item, actor: str, now: datetime.datetime, minutes: int) -> Item:
    until = (now + datetime.timedelta(minutes=minutes)).isoformat(timespec="minutes")
    return replace(item, fields={**item.fields, CLAIMED_BY: actor, CLAIM_EXPIRES: until})


def released(item: Item) -> Item:
    return replace(
        item, fields={k: v for k, v in item.fields.items() if k not in {CLAIMED_BY, CLAIM_EXPIRES}}
    )
