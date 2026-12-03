from __future__ import annotations

from typing import Any

from keel.output import FORMATS, group_rows, project, render

ROWS: list[dict[str, Any]] = [
    {
        "id": "a",
        "collection": "todos",
        "title": "Alpha",
        "state": "open",
        "fields": {"priority": "high"},
    },
    {
        "id": "b",
        "collection": "todos",
        "title": "Beta, with comma",
        "state": "done",
        "fields": {"priority": "low"},
    },
    {"id": "c", "collection": "todos", "title": "Gamma", "state": "open"},
]


def test_project_keeps_the_identifiers_and_the_named_fields() -> None:
    assert project(ROWS[0], ["title", "priority"]) == {
        "id": "a",
        "collection": "todos",
        "title": "Alpha",
        "priority": "high",  # a collection field is found by its bare name
    }
    assert project(ROWS[0], ["fields.priority"])["fields.priority"] == "high"
    assert project(ROWS[2], ["priority"]) == {"id": "c", "collection": "todos"}  # absent: left out
    assert project(ROWS[0], []) == ROWS[0]  # nothing asked, nothing removed


def test_tsv_is_one_line_per_row_with_tabs_and_no_tabs_inside() -> None:
    lines = render("tsv", ROWS, ["id", "state", "priority"])
    assert lines == ["a\topen\thigh", "b\tdone\tlow", "c\topen\t"]
    tabbed = render("tsv", [{"id": "x", "title": "a\tb\nc"}], ["id", "title"])
    assert tabbed == ["x\ta b c"]


def test_compact_is_one_short_line_per_row() -> None:
    assert render("compact", ROWS[:1], ["id", "state", "title"]) == ["a | open | Alpha"]


def test_formats_are_a_registry_so_a_new_one_can_be_added() -> None:
    assert {"tsv", "compact"} <= set(FORMATS)
    FORMATS["ids"] = lambda rows, columns: [str(r["id"]) for r in rows]
    try:
        assert render("ids", ROWS, []) == ["a", "b", "c"]
    finally:
        del FORMATS["ids"]


def test_group_rows_by_a_property_or_a_field_keeps_order_and_marks_missing() -> None:
    groups = group_rows(ROWS, "state")
    assert [(k, [r["id"] for r in rows]) for k, rows in groups] == [
        ("open", ["a", "c"]),
        ("done", ["b"]),
    ]
    by_priority = dict(group_rows(ROWS, "priority"))
    assert [r["id"] for r in by_priority["high"]] == ["a"] and [
        r["id"] for r in by_priority["(none)"]
    ] == ["c"]
