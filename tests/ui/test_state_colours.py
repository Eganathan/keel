"""Every state a built-in workflow can be in has its own colour family on the page."""

from __future__ import annotations

import re
from pathlib import Path

from keel.presets import install_command_center, install_tracker
from keel.store import Workspace

STATIC = Path(__file__).parents[2] / "src" / "keel" / "ui" / "static"
TONES = {"", "info", "warn", "ok", "off"}


def tones() -> dict[str, str]:
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    body = re.search(r"const STATE_TONE = \{(.*?)\};", script, re.DOTALL)
    assert body, "app.js names no state colours"
    return dict(re.findall(r'"?([a-z-]+)"?: "([a-z]*)"', body[1]))


def test_every_built_in_state_has_a_colour(tmp_path: Path) -> None:
    states: set[str] = set()
    for name, install in (("tracker", install_tracker), ("hub", install_command_center)):
        ws = Workspace.init(tmp_path / name / ".keel", name)
        install(ws)
        states |= {s.id for w in Workspace.open(ws.root).list_workflows() for s in w.states}
    assert states and not states - set(tones())
    assert set(tones().values()) <= TONES


def test_states_that_mean_different_things_look_different() -> None:
    seen = tones()
    assert len({seen[s] for s in ("open", "in-progress", "testing", "done", "dropped")}) == 5


def test_each_tone_is_styled_for_chips_buttons_and_columns() -> None:
    style = (STATIC / "style.css").read_text(encoding="utf-8")
    for tone in TONES - {""}:
        assert f".tone-{tone}" in style, tone
