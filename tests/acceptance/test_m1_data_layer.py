"""M1 acceptance tests, written before the code. Each is expected to fail until M1 is built.

`strict=True`: when one starts to pass, pytest reports an error, which forces the marker to be
removed in the same change that makes it pass.
"""

from __future__ import annotations

import pytest

M1 = pytest.mark.xfail(
    strict=True, reason="M1 data layer not built yet", raises=NotImplementedError
)


@M1
def test_create_collection_and_add_item_with_sub_item() -> None:
    raise NotImplementedError


@M1
def test_secret_field_is_stored_as_a_reference_never_a_value() -> None:
    raise NotImplementedError


@M1
def test_search_finds_an_item_in_any_collection_by_title_or_description() -> None:
    raise NotImplementedError


@M1
def test_secret_fields_are_masked_in_search_results() -> None:
    raise NotImplementedError
