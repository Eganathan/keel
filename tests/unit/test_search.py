from __future__ import annotations

import pytest
from tests.helpers import make_item

from keel.errors import ValidationError
from keel.model import Collection, FieldDef
from keel.search import search
from keel.secrets import MASK, SecretRef
from keel.store import Workspace


def test_every_word_must_match_and_case_is_ignored(workspace: Workspace) -> None:
    workspace.add_item(make_item("a", title="Staging Admin", description="Nightly tests"))
    workspace.add_item(make_item("b", title="Staging Viewer", description="Read only"))
    assert [h.id for h in search(workspace, "STAGING nightly")] == ["a"]
    assert search(workspace, "staging missing") == []


def test_title_outranks_tags_which_outrank_description(workspace: Workspace) -> None:
    workspace.add_item(make_item("in-title", title="Payments", description="x"))
    workspace.add_item(make_item("in-description", title="Other", description="payments live here"))
    workspace.add_item(
        make_item(
            "in-field",
            title="Third",
            description="y",
            fields={"email": "qa@example.com", "data_center": "payments"},
        )
    )
    assert [h.id for h in search(workspace, "payments")] == [
        "in-title",
        "in-description",
        "in-field",
    ]


def test_field_values_are_searched_but_secret_references_are_not(workspace: Workspace) -> None:
    ref = SecretRef.parse("env:STAGING_ADMIN_PASSWORD")
    workspace.add_item(make_item(fields={"email": "qa@example.com", "password": ref}))
    assert [h.id for h in search(workspace, "qa@example.com")] == ["staging-admin"]
    assert search(workspace, "STAGING_ADMIN_PASSWORD") == []


def test_sensitive_collections_hide_field_values_entirely(workspace: Workspace) -> None:
    workspace.create_collection(
        Collection(
            "vault",
            "Vault",
            "Sensitive entries.",
            sensitive=True,
            fields=(FieldDef("note", "text"),),
        )
    )
    workspace.add_item(
        make_item("entry", collection="vault", title="Entry", fields={"note": "hidden-words"})
    )
    assert search(workspace, "hidden-words") == []
    (hit,) = search(workspace, "entry")
    assert hit.fields == {"note": MASK}


def test_collection_filter_limit_and_bad_input(workspace: Workspace) -> None:
    for number in range(5):
        workspace.add_item(make_item(f"item-{number}", title=f"Staging {number}"))
    assert len(search(workspace, "staging", limit=3)) == 3
    assert search(workspace, "staging", collection="product-links") == []
    with pytest.raises(ValidationError):
        search(workspace, "   ")
    with pytest.raises(ValidationError):
        search(workspace, "staging", limit=0)
