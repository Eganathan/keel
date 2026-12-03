from __future__ import annotations

import pytest

from keel.errors import KeelError, ValidationError
from keel.spec import schema_dir, validate


def test_schemas_are_found() -> None:
    assert (schema_dir() / "item.schema.json").is_file()


def test_unknown_kind_is_an_error() -> None:
    with pytest.raises(KeelError):
        validate("nothing", {})


def test_error_text_never_repeats_the_offending_value() -> None:
    document = {
        "schema_version": 0,
        "id": "x",
        "collection": "c",
        "title": "t",
        "description": "d",
        "fields": {"password": {"value": "do-not-echo-this"}},
    }
    with pytest.raises(ValidationError) as caught:
        validate("item", document)
    assert "do-not-echo-this" not in str(caught.value)
    assert "secret_ref" in str(caught.value)
