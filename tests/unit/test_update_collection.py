"""Changing a collection never loses what its items hold."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from keel.errors import ConflictError, ValidationError
from keel.model import Collection, FieldDef, Item
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    made = Workspace.init(tmp_path / "ws", "Test")
    fields = (FieldDef("url", "text"), FieldDef("spare", "text"))
    made.create_collection(Collection("links", "Links", "Places to go", fields=fields))
    made.add_item(Item("one", "links", "One", "The first", fields={"url": "https://example.com"}))
    return made


def test_words_view_order_and_new_fields_can_change(ws: Workspace) -> None:
    before = ws.get_collection("links")
    url, _spare = before.fields
    fields = (FieldDef("owner", "text", "Who"), replace(url, label="Address", required=True))
    ws.update_collection(replace(before, title="Sites", view="cards", fields=fields))
    after = ws.get_collection("links")
    assert (after.title, after.view) == ("Sites", "cards")
    assert [f.name for f in after.fields] == ["owner", "url"]
    assert ws.get_item("links", "one").fields == {"url": "https://example.com"}


def test_what_would_lose_or_break_items_is_refused(ws: Workspace) -> None:
    before = ws.get_collection("links")
    url, spare = before.fields
    for fields, why in (
        ((spare,), "cannot be removed"),
        ((replace(url, type="number"), spare), "cannot be made number"),
        ((url, replace(spare, required=True)), "cannot be required"),
        ((url, url), "unique"),
    ):
        with pytest.raises(ValidationError) as refused:
            ws.update_collection(replace(before, fields=fields))
        assert why in str(refused.value) + " ".join(refused.value.problems)
    with pytest.raises(ConflictError):
        ws.update_collection(replace(before, sensitive=True))
    assert ws.get_collection("links") == before
