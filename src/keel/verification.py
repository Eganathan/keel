"""Verification of work: has a passing check been recorded for the code as it is now?

A verification is recorded on the item (`verify_result`, `verified_commit`) by `record_verification` (an agent that
ran its own tests) or `keel verify` (which runs the item's `verify` command, from a terminal or an agent's shell). It counts for a
move that carries the `require_verified` rule while the repository is still at the commit it was recorded at; with
no repository a passing result is enough. Nothing here runs a command.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from keel.gitinfo import head
from keel.model import Item
from keel.projects import item_folder

if TYPE_CHECKING:
    from keel.store import Workspace

RESULT = "verify_result"
COMMIT = "verified_commit"


def verification_problem(workspace: Workspace, item: Item) -> str | None:
    """Why `item` is not verified for the code as it is now, or None when it is."""
    result = str(item.fields.get(RESULT) or "")
    if not result.startswith("pass"):
        shown = "the last one failed" if result.startswith("fail") else "none is recorded"
        return f"no passing verification ({shown}): run `keel verify`, or record the result with record_verification"
    now = head(item_folder(workspace, item))
    recorded = item.fields.get(COMMIT)
    if now is not None and recorded != now:
        return (
            f"the verification was at commit {recorded or 'unknown'} but the code is now at {now}: "
            "verify again"
        )
    return None
