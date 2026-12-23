from __future__ import annotations

import os
from pathlib import Path

import pytest

from keel import pai, smriti
from keel.connectors import secret_ready
from keel.errors import SecretError
from keel.secrets import SecretRef, resolve


@pytest.fixture
def file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "env"
    monkeypatch.setenv("PAI_FILE", str(target))
    monkeypatch.delenv("PAI_DEMO", raising=False)
    return target


def test_env_reference_falls_back_to_the_file(file: Path) -> None:
    file.write_text('# note\nPAI_DEMO=a "b" $c=d\n', encoding="utf-8")
    ref = SecretRef("env", "PAI_DEMO")
    assert resolve(ref) == 'a "b" $c=d'
    assert secret_ready({"secret_ref": str(ref)})
    assert "PAI_DEMO" not in os.environ


def test_the_environment_wins(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file.write_text("PAI_DEMO=from-file\n", encoding="utf-8")
    monkeypatch.setenv("PAI_DEMO", "from-shell")
    assert resolve(SecretRef("env", "PAI_DEMO")) == "from-shell"


def test_no_file_is_not_an_error(file: Path) -> None:
    assert pai.values() == {}
    with pytest.raises(SecretError):
        resolve(SecretRef("env", "PAI_DEMO"))


def test_smriti_settings_come_from_the_file(
    file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMRITI_ENV", str(tmp_path / "none"))
    file.write_text("SMRITI=https://example.test/mcp\nSMRITI_KEY=k\n", encoding="utf-8")
    assert smriti.settings() == ("https://example.test", "k")
