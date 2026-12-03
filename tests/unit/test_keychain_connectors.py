"""Keychain references in connectors, items, the doctor and the command line. The OS keychain is faked."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from tests.helpers import FakeOS, make_item

from keel import secrets
from keel.cli import main
from keel.connectors import load_connectors, secret_ready
from keel.doctor import diagnose
from keel.errors import ValidationError
from keel.model import Collection, FieldDef
from keel.presets import install_tracker
from keel.scrub import Scrubber
from keel.secrets import SecretRef
from keel.store import Workspace
from keel.tools import Toolbox

VALUE = "fake-" + "keychain-token"


@pytest.fixture
def keychain(monkeypatch: pytest.MonkeyPatch) -> FakeOS:
    fake = FakeOS({"bot": VALUE})
    monkeypatch.setattr(secrets, "_run", fake)
    monkeypatch.setattr(sys, "platform", "darwin")
    return fake


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.chdir(tmp_path)
    workspace = Workspace.init(tmp_path / ".keel", "Keychain")
    install_tracker(workspace)
    return workspace


def write_connectors(ws: Workspace, ref: str) -> None:
    (ws.root / "local").mkdir(exist_ok=True)
    document = {
        "schema_version": 0,
        "outbound": "on",
        "connectors": {"hook": {"kind": "cliq", "secret_ref": ref}},
    }
    (ws.root / "local" / "connectors.json").write_text(json.dumps(document), encoding="utf-8")


def test_the_connectors_schema_accepts_keychain_and_still_refuses_junk(ws: Workspace) -> None:
    write_connectors(ws, "keychain:bot")
    assert load_connectors(ws.root)["connectors"]["hook"]["secret_ref"] == "keychain:bot"
    for bad in ("keychain:", "keychain:with space", "file:/etc/passwd", "env:1BAD"):
        write_connectors(ws, bad)
        with pytest.raises(ValidationError):
            load_connectors(ws.root)


def test_a_keychain_connector_is_ready_when_the_entry_exists(
    ws: Workspace, keychain: FakeOS
) -> None:
    write_connectors(ws, "keychain:bot")
    connector = load_connectors(ws.root)["connectors"]["hook"]
    assert secret_ready(connector, {}) is True
    write_connectors(ws, "keychain:absent")
    assert secret_ready(load_connectors(ws.root)["connectors"]["hook"], {}) is False


def test_readiness_of_env_references_and_of_connectors_that_need_no_secret() -> None:
    env = {"kind": "cliq", "secret_ref": "env:SOME_HOOK"}
    assert secret_ready(env, {"SOME_HOOK": "x"}) is True and secret_ready(env, {}) is False
    assert secret_ready({"kind": "email"}, {}) is True


def test_list_connectors_reports_keychain_readiness_without_the_value(
    ws: Workspace, keychain: FakeOS
) -> None:
    write_connectors(ws, "keychain:bot")
    result = Toolbox(ws).call("list_connectors")
    assert result["connectors"][0]["ready"] is True
    assert VALUE not in json.dumps(result)
    assert all("-w" not in c for c in keychain.asked)  # asked only whether it exists


def test_a_value_learned_at_send_time_is_removed_from_later_text(ws: Workspace) -> None:
    scrubber = Scrubber(ws, {})
    assert scrubber.text(f"the token is {VALUE}") == f"the token is {VALUE}"
    scrubber.learn(VALUE)
    assert VALUE not in scrubber.text(f"the token is {VALUE}")
    scrubber.refresh()  # a refresh must not forget what was learned
    assert VALUE not in scrubber.text(VALUE)
    scrubber.learn("abc")  # too short to be worth blanking out
    assert scrubber.text("abc") == "abc"


def test_the_doctor_checks_keychain_entries_of_items_and_connectors(
    ws: Workspace, keychain: FakeOS
) -> None:
    ws.create_collection(
        Collection("logins", "Logins", "Logins.", fields=(FieldDef("password", "secret"),))
    )
    ws.add_item(
        make_item("a", collection="logins", fields={"password": SecretRef("keychain", "bot")})
    )
    ws.add_item(
        make_item("b", collection="logins", fields={"password": SecretRef("keychain", "absent")})
    )
    write_connectors(ws, "keychain:also-absent")
    findings = [f for f in diagnose(ws.root, {}).findings if f.code == "secret"]
    messages = " | ".join(f.message for f in findings)
    assert len(findings) == 2
    assert "absent" in messages and "also-absent" in messages and "keychain" in messages
    assert VALUE not in messages and "bot" not in messages.replace("keychain", "")


def test_connect_can_point_at_a_keychain_entry_instead_of_a_variable(
    ws: Workspace, keychain: FakeOS, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        ["connect", "telegram", "--name", "tg", "--token-keychain", "bot", "--chat", "me=1"]
    )
    assert code == 0
    saved = json.loads((ws.root / "local" / "connectors.json").read_text(encoding="utf-8"))
    assert saved["connectors"]["tg"]["secret_ref"] == "keychain:bot"
    assert VALUE not in capsys.readouterr().out


def test_connect_needs_exactly_one_place_for_the_secret(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    both = ["connect", "cliq", "--webhook-env", "A_B", "--webhook-keychain", "bot"]
    assert main(both) == 1
    assert main(["connect", "cliq"]) == 1
    assert main(["connect", "cliq", "--webhook-keychain", "not a name"]) == 1
    capsys.readouterr()
