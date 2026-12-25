"""Setting an add-on up: the page says how, and a secret that was typed by mistake is neither kept nor repeated."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel import addons
from keel.errors import ValidationError


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("KEEL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PAI_FILE", str(tmp_path / "pai"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr("keel.secrets.keychain_has", lambda name: False)
    monkeypatch.setattr("keel.secrets._keychain_command", lambda name, *, reveal: None)
    addons.turn_on("github")
    return "github"


def token() -> tuple[str, bool]:
    addon = addons.get("github")
    return addons.value_of(addon, addon.settings[0])


def test_a_name_saved_in_pai_is_found_with_nothing_typed(github: str, tmp_path: Path) -> None:
    assert token() == ("env:GITHUB_TOKEN", False)
    (tmp_path / "pai").write_text("GITHUB_TOKEN=not-a-real-value\nOTHER=not-real-either\n")
    assert token() == ("env:GITHUB_TOKEN", True)
    addons.set_value(github, "GITHUB_TOKEN", "OTHER")  # a bare name is enough
    assert token() == ("env:OTHER", True)


@pytest.mark.parametrize("typed", ["ghp_notARealToken123", "abc-123", "env:has space"])
def test_a_secret_typed_by_mistake_is_refused(github: str, tmp_path: Path, typed: str) -> None:
    with pytest.raises(ValidationError) as refused:
        addons.set_value(github, "GITHUB_TOKEN", typed)
    assert typed not in str(refused.value)
    kept = (tmp_path / "home").rglob("addons.json")
    assert all(typed not in p.read_text() for p in kept)


def test_every_secret_of_ours_says_how_to_get_it() -> None:
    for folder in addons.ready().values():
        for setting in addons.read(folder).settings:
            assert not setting.secret or setting.steps, setting.name
    link = addons.read(addons.ready()["github"]).settings[0].link
    for needed in ("issues=write", "pull_requests=write", "contents=write", "statuses=read"):
        assert needed in link


def test_a_link_must_be_https(tmp_path: Path) -> None:
    setting = {"name": "KEY", "secret": True, "link": "javascript:alert(1)"}
    document = {"keel_addon": 1, "name": "x", "run": ["x"], "provides": ["chat"]}
    (tmp_path / "addon.json").write_text(json.dumps({**document, "settings": [setting]}))
    with pytest.raises(ValidationError, match="https"):
        addons.read(tmp_path)
