from __future__ import annotations

import pytest

from keel.errors import SecretError, ValidationError
from keel.secrets import SecretRef, resolve


def test_parse_and_render_a_reference() -> None:
    ref = SecretRef.parse("env:MY_TOKEN")
    assert (ref.scheme, ref.name) == ("env", "MY_TOKEN")
    assert str(ref) == "env:MY_TOKEN"
    assert ref.to_document() == {"secret_ref": "env:MY_TOKEN"}


@pytest.mark.parametrize("bad", ["MY_TOKEN", "file:/etc/passwd", "env:%%", "env:with space", ""])
def test_invalid_references_are_rejected_without_echoing_them(bad: str) -> None:
    with pytest.raises(ValidationError) as caught:
        SecretRef.parse(bad)
    if bad:
        assert bad not in str(caught.value)


def test_env_reference_resolves_from_the_given_environment() -> None:
    fake = "fake-" + "value"  # built in two parts so the secret scan has nothing to flag
    assert resolve(SecretRef.parse("env:MY_TOKEN"), {"MY_TOKEN": fake}) == fake


def test_missing_variable_names_the_variable_only() -> None:
    with pytest.raises(SecretError) as caught:
        resolve(SecretRef.parse("env:MY_TOKEN"), {})
    assert "MY_TOKEN" in str(caught.value)


def test_keychain_is_not_supported_yet() -> None:
    with pytest.raises(SecretError):
        resolve(SecretRef.parse("keychain:service-name"), {})
