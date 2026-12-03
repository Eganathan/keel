"""Filtering items by their field values: the `where` of `list_items` and `keel list --where`.

A condition is `field: value`. The value is compared as text; `*` means "set" (not empty) and `!` means "not set".
All conditions must hold. A field the collection does not define is refused, so a typo is an error and not an
empty list.
"""

from __future__ import annotations

from collections.abc import Mapping

from keel.errors import ValidationError
from keel.model import Collection, Item

SET = "*"
UNSET = "!"


def check_where(collection: Collection, where: Mapping[str, str]) -> None:
    known = {f.name for f in collection.fields}
    for name in where:
        if name not in known:
            raise ValidationError(
                f"{name} is not a field of {collection.id} (fields: {', '.join(sorted(known)) or 'none'})"
            )


def _holds(item: Item, name: str, wanted: str) -> bool:
    value = item.fields.get(name)
    if isinstance(value, tuple | list):
        value = ",".join(str(v) for v in value)
    present = value not in (None, "")
    if wanted == SET:
        return present
    if wanted == UNSET:
        return not present
    return present and str(value) == wanted


def matches(item: Item, where: Mapping[str, str]) -> bool:
    return all(_holds(item, name, wanted) for name, wanted in where.items())
