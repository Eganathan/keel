"""Shaping what a read returns: pick fields, group rows, print them compactly.

Agents mostly need an id, a title and a field or two, and scripts need fixed columns. These helpers work on the
plain dictionaries the tools return, so the tools (field selection) and the command line (formats, grouping) share
one definition of "a field". Formats are a registry: a new one is a function added to `FORMATS`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

Row = Mapping[str, Any]
Format = Callable[[Sequence[Row], Sequence[str]], list[str]]

KEEP = ("id", "collection")  # always kept, so a row stays identifiable
NONE_LABEL = "(none)"


def lookup(row: Row, name: str) -> Any:
    """A row's value for `name`: a property (`title`), a collection field by bare name (`priority`) or by
    `fields.priority`. None when the row does not have it."""
    if name in row:
        return row[name]
    inner = row.get("fields")
    if not isinstance(inner, Mapping):
        return None
    return inner.get(name.removeprefix("fields."))


def project(row: Row, wanted: Sequence[str]) -> dict[str, Any]:
    """The row with only the identifiers and the wanted fields; with nothing wanted, the row as it is."""
    if not wanted:
        return dict(row)
    out = {key: row[key] for key in KEEP if key in row}
    for name in wanted:
        value = lookup(row, name)
        if value is not None:
            out[name] = value
    return out


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list | tuple):
        value = ",".join(str(v) for v in value)
    return " ".join(str(value).split())  # one line, no tabs: safe in a TSV or a compact line


def _tsv(rows: Sequence[Row], columns: Sequence[str]) -> list[str]:
    return ["\t".join(_cell(lookup(r, c)) for c in columns) for r in rows]


def _compact(rows: Sequence[Row], columns: Sequence[str]) -> list[str]:
    return [" | ".join(_cell(lookup(r, c)) for c in columns) for r in rows]


FORMATS: dict[str, Format] = {"tsv": _tsv, "compact": _compact}


def render(name: str, rows: Sequence[Row], columns: Sequence[str]) -> list[str]:
    return FORMATS[name](rows, columns)


def group_rows(rows: Sequence[Row], key: str) -> list[tuple[str, list[Row]]]:
    """The rows grouped by a property or field, groups in order of first appearance."""
    groups: dict[str, list[Row]] = {}
    for row in rows:
        label = _cell(lookup(row, key)) or NONE_LABEL
        groups.setdefault(label, []).append(row)
    return list(groups.items())
