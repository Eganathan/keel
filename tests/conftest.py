from __future__ import annotations

import os
from pathlib import Path

import pytest

from keel.store import Workspace
from tests.helpers import ACCOUNTS, LINKS


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    ws = Workspace.init(tmp_path / "ws", "Test workspace")
    ws.create_collection(ACCOUNTS)
    ws.create_collection(LINKS)
    return ws


@pytest.fixture(autouse=True)
def no_typing_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The "typing" indicator is a small background process; tests must never leave one running."""
    from keel import notify

    monkeypatch.setattr(notify, "start_typing", lambda home, key: None)


@pytest.fixture(autouse=True)
def own_keel_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test reads or writes the real machine-wide Keel folder (Telegram config, registries, logs)."""
    if "KEEL_HOME" not in os.environ:
        monkeypatch.setenv("KEEL_HOME", str(tmp_path_factory.mktemp("keel-home")))


@pytest.fixture(autouse=True)
def no_profiles(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads or writes the owner's per-folder settings."""
    monkeypatch.setenv("KEEL_PROFILES", str(tmp_path_factory.mktemp("profiles") / "profiles.json"))


@pytest.fixture(autouse=True)
def no_pai(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads the owner's real variables."""
    monkeypatch.setenv("PAI_FILE", str(tmp_path_factory.mktemp("pai") / "env"))


@pytest.fixture(autouse=True)
def no_smriti(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads the owner's real memory."""
    for name in ("SMRITI", "SMRITI_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SMRITI_ENV", os.devnull)


@pytest.fixture(autouse=True)
def no_actor(monkeypatch: pytest.MonkeyPatch) -> None:
    """A crew agent runs the tests with KEEL_ACTOR set, which changes who holds claims and silences pings."""
    monkeypatch.delenv("KEEL_ACTOR", raising=False)


@pytest.fixture(autouse=True)
def own_claude_config(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test reads the real user settings of Claude Code (skill switches are looked up there)."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path_factory.mktemp("claude-config")))
