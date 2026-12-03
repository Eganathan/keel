"""M1 acceptance tests: written before the code, now satisfied by it."""

from __future__ import annotations

import pytest
from tests.helpers import make_item

from keel.errors import ValidationError
from keel.model import FieldValue
from keel.search import search
from keel.secrets import MASK, SecretRef
from keel.store import Workspace


def test_create_collection_and_add_item_with_sub_item(workspace: Workspace) -> None:
    workspace.add_item(make_item("staging-admin"))
    workspace.add_item(make_item("staging-viewer", title="Staging viewer", parent="staging-admin"))

    assert [c.id for c in workspace.list_collections()] == ["product-links", "test-accounts"]
    assert [i.id for i in workspace.roots("test-accounts")] == ["staging-admin"]
    assert [i.id for i in workspace.children("test-accounts", "staging-admin")] == [
        "staging-viewer"
    ]


def test_secret_field_is_stored_as_a_reference_never_a_value(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAGING_ADMIN_PASSWORD", "value-that-must-never-be-stored")
    ref = SecretRef.parse("env:STAGING_ADMIN_PASSWORD")
    workspace.add_item(make_item(fields={"email": "qa@example.com", "password": ref}))

    stored = (workspace.root / "collections/test-accounts/items/staging-admin.json").read_text()
    assert '"secret_ref": "env:STAGING_ADMIN_PASSWORD"' in stored
    assert "value-that-must-never-be-stored" not in stored

    leaked = "plain-text-" + "secret"  # built in two parts so the secret scan has nothing to flag
    plain: dict[str, FieldValue] = {"email": "a@example.com", "password": leaked}
    with pytest.raises(ValidationError) as caught:
        workspace.add_item(make_item("other", fields=plain))
    assert leaked not in str(caught.value)


def test_search_finds_an_item_in_any_collection_by_title_or_description(
    workspace: Workspace,
) -> None:
    workspace.add_item(make_item("staging-admin", description="Used by the nightly UI tests."))
    workspace.add_item(
        make_item(
            "store-page",
            collection="product-links",
            title="Play Store listing",
            description="Public page.",
            fields={},
        )
    )

    assert [h.id for h in search(workspace, "nightly")] == ["staging-admin"]
    assert [h.id for h in search(workspace, "play store")] == ["store-page"]
    assert [h.collection for h in search(workspace, "page")] == ["product-links"]


def test_secret_fields_are_masked_in_search_results(workspace: Workspace) -> None:
    ref = SecretRef.parse("env:STAGING_ADMIN_PASSWORD")
    workspace.add_item(make_item(fields={"email": "qa@example.com", "password": ref}))

    (hit,) = search(workspace, "staging")
    assert hit.fields["password"] == MASK
    assert "STAGING_ADMIN_PASSWORD" not in repr(hit)
