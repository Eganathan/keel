"""Batch writes: many add, update and move operations in one call, all or nothing.

Each operation is a call to the tool of the same name, with that tool's own argument checks and rules, so a batch
can never do what the single tools refuse. Operations run in order (a later one may build on an earlier one: add a
parent, then its child). Before an operation touches an item, the item's stored form is remembered; if any
operation fails, everything is put back in reverse order and the error names the operation that failed. With
`dry_run` the same happens and then everything is put back, so a dry run proves the batch would succeed.

To make another tool batchable, add its name to `BATCHABLE`: it must take `collection` and `id` arguments, since
those say what to remember.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from keel.errors import KeelError, ValidationError
from keel.model import Item
from keel.store import Workspace

BATCHABLE = ("add_item", "update_item", "move_item")
MAX_OPERATIONS = 200

Invoke = Callable[[str, dict[str, Any]], Any]


class Undo:
    """The stored form of every item a batch touches, taken before the first touch, to put it all back."""

    def __init__(self, workspace: Workspace) -> None:
        self._workspace = workspace
        self._before: dict[tuple[str, str], Item | None] = {}

    def remember(self, collection: str, item_id: str) -> None:
        key = (collection, item_id)
        if key in self._before:
            return
        try:
            self._before[key] = self._workspace.get_item(collection, item_id)
        except KeelError:
            self._before[key] = None  # not there yet: undoing means removing it

    def restore(self) -> None:
        for (collection, item_id), item in reversed(list(self._before.items())):
            try:
                if item is None:
                    self._workspace.delete_item(collection, item_id, cascade=True)
                else:
                    self._workspace.update_item(item, keep_state=True)
            except KeelError:
                continue  # an item that was never written, or already gone


def target_of(workspace: Workspace, arguments: Mapping[str, Any]) -> tuple[str, str] | None:
    collection, item_id = arguments.get("collection"), arguments.get("id")
    if isinstance(collection, str) and isinstance(item_id, str):
        return workspace.resolve_collection(collection), item_id
    return None


def run_batch(
    workspace: Workspace,
    operations: Sequence[Mapping[str, Any]],
    invoke: Invoke,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run `operations` through `invoke(tool, arguments)`. Raises ValidationError (naming the operation) after
    putting everything back if one fails."""
    if not operations or len(operations) > MAX_OPERATIONS:
        raise ValidationError(f"a batch needs between 1 and {MAX_OPERATIONS} operations")
    undo = Undo(workspace)
    results: list[dict[str, Any]] = []
    try:
        for number, operation in enumerate(operations, start=1):
            name = operation.get("op")
            arguments = operation.get("arguments")
            if name not in BATCHABLE or not isinstance(arguments, dict):
                raise ValidationError(
                    f"operation {number}: needs an op ({', '.join(BATCHABLE)}) and an arguments object"
                )
            try:
                target = target_of(workspace, arguments)
                if target:
                    undo.remember(*target)
                shown = invoke(name, dict(arguments))
            except KeelError as error:
                label = f"{target[0]}/{target[1]}" if target else "?"
                raise ValidationError(
                    f"operation {number} ({name} {label}): {error}; nothing was changed"
                ) from error
            results.append(
                {
                    "op": name,
                    "collection": shown["collection"],
                    "id": shown["id"],
                    "state": shown.get("state"),
                }
            )
    except BaseException:
        undo.restore()
        raise
    if dry_run:
        undo.restore()
    return {"applied": not dry_run, "dry_run": dry_run, "count": len(results), "results": results}
