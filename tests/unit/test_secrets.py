from __future__ import annotations

import shutil
import sys

import pytest
from tests.helpers import FakeOS

from keel import secrets
from keel.errors import SecretError, ValidationError
from keel.secrets import SecretRef, keychain_has, resolve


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


FAKE = "fake-" + "keychain-value"


@pytest.fixture
def keychain(monkeypatch: pytest.MonkeyPatch) -> FakeOS:
    fake = FakeOS({"service-name": FAKE})
    monkeypatch.setattr(secrets, "_run", fake)
    monkeypatch.setattr(sys, "platform", fake.platform)
    return fake


def test_a_keychain_reference_resolves_through_the_operating_system(keychain: FakeOS) -> None:
    assert resolve(SecretRef.parse("keychain:service-name"), {}) == FAKE
    command = keychain.asked[-1]
    assert command[:2] == ["security", "find-generic-password"] and "-w" in command
    assert command[command.index("-s") + 1] == "keel"  # one service name for everything Keel stores


def test_a_missing_entry_names_the_reference_only(keychain: FakeOS) -> None:
    with pytest.raises(SecretError) as caught:
        resolve(SecretRef.parse("keychain:absent"), {})
    assert "keychain:absent" in str(caught.value) and FAKE not in str(caught.value)


def test_checking_that_an_entry_exists_never_asks_for_its_value(keychain: FakeOS) -> None:
    assert keychain_has("service-name") is True and keychain_has("absent") is False
    assert all("-w" not in c for c in keychain.asked)


def test_linux_uses_secret_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeOS({"service-name": FAKE}, platform="linux")
    monkeypatch.setattr(secrets, "_run", fake)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/secret-tool")
    assert resolve(SecretRef.parse("keychain:service-name"), {}) == FAKE
    assert fake.asked[-1][0] == "secret-tool"


def test_a_system_without_a_keychain_command_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(SecretError, match="no keychain"):
        resolve(SecretRef.parse("keychain:service-name"), {})
    assert keychain_has("service-name") is False


def test_the_real_runner_returns_none_for_a_command_that_fails() -> None:
    assert secrets._run(["false"]) is None
    assert secrets._run(["this-command-does-not-exist-keel"]) is None
