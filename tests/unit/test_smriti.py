"""Smriti in the briefing: read when this machine is connected, and never in the way."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from keel import smriti
from keel.briefing_text import render
from keel.store import Workspace
from keel.tools import Toolbox

BRIEF = {
    "preferences": [{"id": "a1", "text": "Keep screens\nlean", "by": "owner"}],
    "goals": [],
    "projects": [{"name": "site", "summary": "Live", "by": "agent"}],
    "save_when": ["Save as you go."],
    "waiting_for_owner": 2,
}
KEY = "test-key"  # secret-scan: allow


class _Server(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.headers["X-API-Key"] != KEY:
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"data": BRIEF}).encode())

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    made = HTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{made.server_port}/api/v1/smriti"
    made.shutdown()
    made.server_close()


def test_not_connected_adds_nothing(workspace: Workspace) -> None:
    assert smriti.memory(None) is None
    assert "memory" not in Toolbox(workspace, client="cli").call("briefing")


def test_the_brief_is_part_of_the_briefing(
    workspace: Workspace, server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / "smriti.env"
    env.write_text(f"# mine\nexport SMRITI={server}\nexport SMRITI_KEY='{KEY}'\n")
    monkeypatch.setenv("SMRITI_ENV", str(env))
    briefing = Toolbox(workspace, client="cli").call("briefing")
    text = "\n".join(render(briefing))
    assert "Keep screens lean [owner, id a1]" in text
    assert "- Live [site, id" not in text and "- site: Live" in text
    assert "When to save: Save as you go." in text
    assert "Waiting for the owner's yes: 2" in text
    # The local page shows no memory.
    assert "memory" not in Toolbox(workspace, client="ui").call("briefing")


def test_the_mcp_address_works_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMRITI", "https://example.com/api/v1/smriti/mcp/")
    monkeypatch.setenv("SMRITI_KEY", KEY)
    assert smriti.settings() == ("https://example.com/api/v1/smriti", KEY)


def test_a_refused_key_or_plain_http_is_said_not_raised(
    server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMRITI", server)
    monkeypatch.setenv("SMRITI_KEY", "wrong")
    assert "could not be read" in "\n".join(smriti.lines(smriti.memory(None) or {}))
    monkeypatch.setenv("SMRITI", "http://example.com/api/v1/smriti")
    assert "https" in (smriti.memory(None) or {})["error"]


def test_a_line_says_when_it_was_said_and_when_it_is_only_a_guess() -> None:
    data = {
        "preferences": [
            {"text": "a", "by": "owner", "id": "1", "created_at": "2026-12-20T10:00:00Z"}
        ],
        "notes": [{"text": "b", "by": "claude", "id": "2", "basis": "guessed"}],
    }
    out = "\n".join(smriti.lines(data))
    assert "a [owner, 2026-12-20, id 1]" in out and "b [claude, a guess, id 2]" in out
