"""Settings says in one line how each page stands, and links only to pages there are."""

from __future__ import annotations

import re
from pathlib import Path

from keel.presets import install_tracker
from keel.store import Workspace
from keel.ui import remote, settings_api
from keel.ui.server import STATIC, State


def test_each_page_has_a_line(tmp_path: Path) -> None:
    install_tracker(Workspace.init(tmp_path / ".keel", "Test"))
    said = settings_api.api_settings(State(tmp_path / ".keel", tmp_path, ""), {}, None)
    assert said["phone"]["text"] == "Not set up" and said["extensions"]["text"] == "Not set up"
    assert said["addons"]["text"] == "None on" and said["controls"]["text"] == "0 actions"
    pages = re.findall(r'\["([a-z/~-]+)", "[A-Z]', (STATIC / "settings.js").read_text("utf-8"))
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert len(pages) == 12
    for page in pages:
        assert f'["{page}"' in app or page.startswith("crew/"), page
    assert {p for p in said if p != "crew"} <= set(pages)
    assert "/api/settings" not in remote.GET  # a phone changes no settings
