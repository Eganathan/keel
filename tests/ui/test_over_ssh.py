"""On a server the link does not open by itself: `keel ui` says what to do on the person's own computer."""

from __future__ import annotations

import pytest

from keel.ui.server import over_ssh


def test_on_a_server_it_gives_the_line_to_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER", "dev")
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    assert over_ssh(8765) == ""
    monkeypatch.setenv("SSH_CONNECTION", "192.0.2.1 50000 192.0.2.7 22")
    assert "ssh -L 8765:127.0.0.1:8765 dev@192.0.2.7" in over_ssh(8765)
    monkeypatch.setenv("SSH_CONNECTION", "192.0.2.1 50000 192.0.2.7 2222")
    assert "ssh -p 2222 -L 9:127.0.0.1:9 dev@" in over_ssh(9)
