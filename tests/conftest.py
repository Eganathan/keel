from __future__ import annotations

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
