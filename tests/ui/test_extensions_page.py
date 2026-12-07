# ruff: noqa: F811
"""The Extensions page's API: Telegram's settings (never its token) and the lists of tools find_tool can suggest."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.ui.test_server import Client, live, project  # noqa: F401 - the fixtures

from keel import notify

FAKE_REF = "env:FAKE_BOT"


@pytest.fixture
def telegram() -> None:
    notify.save_config(notify.user_dir(), notify.Config(token_ref=FAKE_REF, chat_id="42"))


def test_without_telegram_the_page_says_so_and_changes_nothing(live: Client) -> None:
    status, data = live.get("/api/extensions")
    assert status == 200 and data["telegram"] == {"installed": False} and data["registries"] == []
    assert live.post("/api/extensions/set", {"field": "midturn", "value": False})[0] == 400
    assert live.post("/api/extensions/pause", {"paused": True})[0] == 400


def test_settings_change_and_pause_resume(live: Client, telegram: None) -> None:
    _, data = live.get("/api/extensions")
    assert data["telegram"]["installed"] and data["telegram"]["midturn"] is True
    assert (
        "token" not in str(data).lower()
    )  # nothing about the bot's token is ever sent to the page
    assert live.post("/api/extensions/set", {"field": "midturn", "value": False})[0] == 200
    assert live.post("/api/extensions/set", {"field": "detail", "value": "full"})[0] == 200
    assert live.post("/api/extensions/set", {"field": "listen_minutes", "value": 9999})[0] == 200
    after = live.get("/api/extensions")[1]["telegram"]
    assert (
        after["midturn"] is False and after["detail"] == "full" and after["listen_minutes"] == 240
    )
    assert live.post("/api/extensions/pause", {"paused": True})[1]["paused"] is True
    assert live.get("/api/extensions")[1]["telegram"]["paused"] is True
    assert live.post("/api/extensions/pause", {"paused": False})[1]["paused"] is False


@pytest.mark.parametrize(
    "body",
    [
        {
            "field": "token_ref",
            "value": "env:OTHER",
        },  # the token reference is not changeable from the page
        {"field": "chat_id", "value": "1"},
        {"field": "midturn", "value": "yes"},
        {"field": "detail", "value": "everything"},
        {"field": "listen_minutes", "value": True},
        {"field": "listen_minutes", "value": "5"},
    ],
)
def test_only_known_settings_with_valid_values_are_accepted(
    live: Client, telegram: None, body: dict[str, object]
) -> None:
    assert live.post("/api/extensions/set", body)[0] == 400


def test_a_tool_list_must_be_https_and_a_bad_address_is_refused(
    live: Client, project: Path
) -> None:
    assert (
        live.post("/api/extensions/registry/add", {"url": "http://example.com/index.json"})[0]
        == 400
    )
    assert live.post("/api/extensions/registry/add", {"url": ""})[0] == 400
    assert live.get("/api/extensions")[1]["registries"] == []
