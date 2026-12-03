"""The fields that make a collection hold *work*: who owns it, what blocks it, who has claimed it, how it is
verified, which branch it lives on and the notes for the next session.

They are ordinary collection fields, defined by the presets (`WORK_FIELDS`), so a team can rename or drop them; the
behaviours in this module work only on collections that define the fields they use and say so when one does not.
"""

from __future__ import annotations

from keel.errors import ConflictError
from keel.model import Collection, FieldDef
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


def require_fields(collection: Collection, *names: str) -> None:
    """Raise unless `collection` defines every field named, saying how to get them."""
    have = {f.name for f in collection.fields}
    missing = [n for n in names if n not in have]
    if missing:
        raise ConflictError(
            f"collection {collection.id} has no {', '.join(missing)} field; add it, or run `keel upgrade` "
            "to give the work collections the work fields"
        )
