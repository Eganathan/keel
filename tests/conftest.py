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
