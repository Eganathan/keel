"""One list of every secret the workspace refers to, found or not, and where it is used. Never a value."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import ACCOUNTS, make_item

from keel import secret_status
from keel.cli import main
from keel.model import FieldValue
from keel.secrets import SecretRef
from keel.store import Workspace

VALUE = "never-show-" + "this-value"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setenv("KEEL_SECRET_SET", VALUE)
    monkeypatch.delenv("KEEL_SECRET_GONE", raising=False)
    workspace = Workspace.init(tmp_path / "p" / ".keel", "Secrets")
    workspace.create_collection(ACCOUNTS)
    fields: dict[str, FieldValue] = {
        "email": "a@example.com",
        "password": SecretRef("env", "KEEL_SECRET_SET"),
    }
    workspace.add_item(make_item("alpha", fields=fields))
    gone: dict[str, FieldValue] = {
        "email": "b@example.com",
        "password": SecretRef("env", "KEEL_SECRET_GONE"),
    }
    workspace.add_item(make_item("beta", fields=gone))
    shared: dict[str, FieldValue] = {
        "email": "c@example.com",
        "password": SecretRef("env", "KEEL_SECRET_GONE"),
    }
    workspace.add_item(make_item("gamma", fields=shared))
    (workspace.root / "local").mkdir()
    (workspace.root / "local" / "connectors.json").write_text(
        json.dumps(
            {
                "schema_version": 0,
                "outbound": "off",
                "connectors": {"me": {"kind": "cliq", "secret_ref": "env:KEEL_SECRET_SET"}},
            }
        ),
        encoding="utf-8",
    )
    return workspace


def test_every_reference_is_listed_once_with_where_it_is_used_and_whether_it_is_found(
    ws: Workspace,
) -> None:
    found = {(s["scheme"], s["name"]): s for s in secret_status.secrets(ws)}
    assert set(found) == {("env", "KEEL_SECRET_SET"), ("env", "KEEL_SECRET_GONE")}
    present, missing = found[("env", "KEEL_SECRET_SET")], found[("env", "KEEL_SECRET_GONE")]
    assert present["found"] is True and missing["found"] is False
    assert sorted(present["used_by"]) == ["connector me", "test-accounts/alpha: password"]
    assert sorted(missing["used_by"]) == [
        "test-accounts/beta: password",
        "test-accounts/gamma: password",
    ]


def test_missing_secrets_come_first_and_no_value_is_ever_returned(ws: Workspace) -> None:
    listing = secret_status.secrets(ws)
    assert [s["found"] for s in listing] == [False, True]
    assert VALUE not in json.dumps(listing)


def test_a_workspace_with_no_secrets_lists_none(tmp_path: Path) -> None:
    assert secret_status.secrets(Workspace.init(tmp_path / ".keel", "Empty")) == []


def test_the_command_lists_and_exits_non_zero_while_something_is_missing(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["secrets", "--workspace", str(ws.root)]) == 1
    out = capsys.readouterr().out
    assert "missing  env:KEEL_SECRET_GONE" in out and "found    env:KEEL_SECRET_SET" in out
    assert "keel connectors" not in out and VALUE not in out
    assert main(["secrets", "--json", "--workspace", str(ws.root)]) == 1
    assert json.loads(capsys.readouterr().out)["secrets"][0]["found"] is False
