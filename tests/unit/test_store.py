from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import ACCOUNTS, make_item

from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.model import Collection, FieldDef, FieldValue
from keel.store import Workspace


def test_init_refuses_an_existing_workspace(tmp_path: Path) -> None:
    Workspace.init(tmp_path / "ws", "One")
    with pytest.raises(ConflictError):
        Workspace.init(tmp_path / "ws", "Two")


def test_open_requires_a_config_file(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        Workspace.open(tmp_path)


def test_reopen_reads_what_was_written(workspace: Workspace) -> None:
    workspace.add_item(
        make_item(fields={"email": "qa@example.com", "labels": ["a", "b"], "visits": 3})
    )
    again = Workspace.open(workspace.root).get_item("test-accounts", "staging-admin")
    assert again.fields == {"email": "qa@example.com", "labels": ["a", "b"], "visits": 3}


def test_duplicate_collection_and_item_are_refused(workspace: Workspace) -> None:
    with pytest.raises(ConflictError):
        workspace.create_collection(ACCOUNTS)
    workspace.add_item(make_item())
    with pytest.raises(ConflictError):
        workspace.add_item(make_item())


def test_collection_field_names_must_be_unique(workspace: Workspace) -> None:
    twice = Collection(
        "dupes",
        "Dupes",
        "Two fields with one name.",
        fields=(FieldDef("a", "text"), FieldDef("a", "text")),
    )
    with pytest.raises(ValidationError):
        workspace.create_collection(twice)


@pytest.mark.parametrize("bad", ["../escape", "UPPER", "with space", "", "-leading", "a/b"])
def test_ids_that_could_escape_the_folder_are_rejected(workspace: Workspace, bad: str) -> None:
    with pytest.raises(ValidationError):
        workspace.get_item("test-accounts", bad)
    with pytest.raises(ValidationError):
        workspace.get_collection(bad)


@pytest.mark.parametrize(
    ("fields", "fragment"),
    [
        ({"email": "qa@example.com", "nope": "x"}, "not defined"),
        ({"data_center": "in"}, "required"),
        ({"email": 5}, "must be text"),
        ({"email": "a", "visits": True}, "a number"),
        ({"email": "a", "since": "yesterday"}, "date"),
        ({"email": "a", "labels": "not-a-list"}, "list"),
        ({"email": "a", "home": "ftp://example.com"}, "http or https"),
    ],
)
def test_fields_must_fit_the_collection(
    workspace: Workspace, fields: dict[str, FieldValue], fragment: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        workspace.add_item(make_item(fields=fields))
    assert fragment in str(caught.value)


def test_item_url_and_last_verified_are_checked(workspace: Workspace) -> None:
    with pytest.raises(ValidationError):
        workspace.add_item(make_item(url="not a url"))
    with pytest.raises(ValidationError):
        workspace.add_item(make_item(last_verified="2026-13-45"))


def test_parent_must_exist_and_cycles_are_refused(workspace: Workspace) -> None:
    with pytest.raises(ConflictError):
        workspace.add_item(make_item("child", parent="missing"))
    with pytest.raises(ConflictError):
        workspace.add_item(make_item("self", parent="self"))
    workspace.add_item(make_item("a"))
    workspace.add_item(make_item("b", parent="a"))
    workspace.add_item(make_item("c", parent="b"))
    with pytest.raises(ConflictError):
        workspace.update_item(make_item("a", parent="c"))


def test_update_replaces_an_item_and_requires_it_to_exist(workspace: Workspace) -> None:
    with pytest.raises(NotFoundError):
        workspace.update_item(make_item())
    workspace.add_item(make_item())
    workspace.update_item(make_item(title="Renamed"))
    assert workspace.get_item("test-accounts", "staging-admin").title == "Renamed"


def test_delete_refuses_sub_items_unless_cascade(workspace: Workspace) -> None:
    workspace.add_item(make_item("a"))
    workspace.add_item(make_item("b", parent="a"))
    workspace.add_item(make_item("c", parent="b"))
    with pytest.raises(ConflictError) as caught:
        workspace.delete_item("test-accounts", "a")
    assert "b" in str(caught.value) and "c" in str(caught.value)
    assert len(workspace.list_items("test-accounts")) == 3

    assert workspace.delete_item("test-accounts", "a", cascade=True) == ["c", "b", "a"]
    assert workspace.list_items("test-accounts") == []


def test_delete_leaf_and_missing(workspace: Workspace) -> None:
    workspace.add_item(make_item("a"))
    assert workspace.delete_item("test-accounts", "a") == ["a"]
    with pytest.raises(NotFoundError):
        workspace.delete_item("test-accounts", "a")


def test_writes_leave_no_temporary_files(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    workspace.update_item(make_item(title="Again"))
    leftovers = [p.name for p in workspace.root.rglob(".tmp-*")]
    assert leftovers == []


def test_a_corrupt_item_file_is_reported_not_ignored(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    path = workspace.root / "collections/test-accounts/items/staging-admin.json"
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValidationError):
        workspace.list_items("test-accounts")
    path.write_text('{"schema_version": 0, "id": "staging-admin"}', encoding="utf-8")
    with pytest.raises(ValidationError) as caught:
        workspace.get_item("test-accounts", "staging-admin")
    assert "staging-admin.json" in str(caught.value)
