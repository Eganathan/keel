"""Checks a person runs on a connector before trusting it. A local fake stands in for Telegram and for SMTP;
nothing leaves the machine, and no message or error may hold a token."""

from __future__ import annotations

import json
import smtplib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import FakeTelegram, start_fake_telegram

from keel import connector_checks as checks
from keel.connectors import SendError

TOKEN = ":".join(["123456789", "B" * 30])  # a fake bot token, built in parts for the secret scan


@pytest.fixture
def telegram() -> Iterator[tuple[FakeTelegram, dict[str, Any]]]:
    state, base, stop = start_fake_telegram()
    yield state, {"kind": "telegram", "api_base": base}
    stop()


def reply(state: FakeTelegram, method: str, status: int, document: dict[str, Any]) -> None:
    state.replies[method] = (status, document)


# -- Telegram ----------------------------------------------------------------------------------------------


def test_the_bot_is_identified_from_its_token(
    telegram: tuple[FakeTelegram, dict[str, Any]],
) -> None:
    state, connector = telegram
    reply(
        state,
        "getMe",
        200,
        {
            "ok": True,
            "result": {
                "id": 7,
                "is_bot": True,
                "first_name": "Keel Bot",
                "username": "keel_helper_bot",
                "can_join_groups": True,
                "can_read_all_group_messages": False,
            },
        },
    )
    bot = checks.telegram_bot(connector, TOKEN)
    assert bot == {
        "id": 7,
        "name": "Keel Bot",
        "username": "keel_helper_bot",
        "can_join_groups": True,
        "reads_all_group_messages": False,
    }


@pytest.mark.parametrize(
    ("status", "needle"),
    [(401, "rejected"), (404, "rejected"), (429, "slow down"), (500, "code 500")],
)
def test_a_refusal_is_said_in_plain_words_and_never_holds_the_token(
    telegram: tuple[FakeTelegram, dict[str, Any]], status: int, needle: str
) -> None:
    state, connector = telegram
    reply(
        state,
        "getMe",
        status,
        {"ok": False, "error_code": status, "description": f"Unauthorized {TOKEN}"},
    )
    with pytest.raises(SendError) as caught:
        checks.telegram_bot(connector, TOKEN)
    assert (
        needle in str(caught.value)
        and TOKEN not in str(caught.value)
        and "123456789" not in str(caught.value)
    )


def test_an_unreachable_service_is_reported_without_an_address(
    telegram: tuple[FakeTelegram, dict[str, Any]],
) -> None:
    _, connector = telegram
    with pytest.raises(SendError, match="could not be reached") as caught:
        checks.telegram_bot({**connector, "api_base": "http://127.0.0.1:9"}, TOKEN)
    assert "127.0.0.1" not in str(caught.value)


def test_chats_that_wrote_to_the_bot_are_listed_once_newest_first(
    telegram: tuple[FakeTelegram, dict[str, Any]],
) -> None:
    state, connector = telegram
    updates = [
        {
            "update_id": 1,
            "message": {
                "date": 100,
                "chat": {
                    "id": 42,
                    "type": "private",
                    "first_name": "Asha",
                    "last_name": "K",
                    "username": "asha",
                },
            },
        },
        {
            "update_id": 2,
            "message": {"date": 300, "chat": {"id": -1001, "type": "supergroup", "title": "Team"}},
        },
        {
            "update_id": 3,
            "channel_post": {
                "date": 200,
                "chat": {"id": -1002, "type": "channel", "title": "News"},
            },
        },
        {
            "update_id": 4,
            "message": {
                "date": 400,
                "chat": {"id": 42, "type": "private", "first_name": "Asha", "last_name": "K"},
            },
        },
        {
            "update_id": 5,
            "my_chat_member": {"date": 250, "chat": {"id": -1003, "type": "group", "title": "Ops"}},
        },
    ]
    reply(state, "getUpdates", 200, {"ok": True, "result": updates})
    found = checks.telegram_chats(connector, TOKEN)
    assert [c["id"] for c in found] == ["42", "-1001", "-1003", "-1002"]  # newest first, 42 once
    assert found[0] == {"id": "42", "type": "private", "title": "Asha K", "username": "asha"}
    assert found[1]["type"] == "supergroup" and found[1]["title"] == "Team"
    assert (
        state.calls[-1][0] == "getUpdates" and "offset" not in state.calls[-1][1]
    )  # reading never confirms updates


def test_no_chats_and_a_webhook_are_explained(
    telegram: tuple[FakeTelegram, dict[str, Any]],
) -> None:
    state, connector = telegram
    reply(state, "getUpdates", 200, {"ok": True, "result": []})
    assert checks.telegram_chats(connector, TOKEN) == []
    reply(
        state,
        "getUpdates",
        409,
        {
            "ok": False,
            "error_code": 409,
            "description": "Conflict: can't use getUpdates method while webhook is active",
        },
    )
    with pytest.raises(SendError, match="webhook"):
        checks.telegram_chats(connector, TOKEN)


# -- email -------------------------------------------------------------------------------------------------


class FakeSMTP:
    log: list[str] = []
    reject = False
    unreachable = False

    def __init__(self, host: str, port: int, **_: Any) -> None:
        if FakeSMTP.unreachable:
            raise OSError("no route")
        FakeSMTP.log.append(f"connect {port}")

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *_: object) -> None:
        FakeSMTP.log.append("quit")

    def starttls(self, **_: Any) -> None:
        FakeSMTP.log.append("starttls")

    def login(self, user: str, password: str) -> None:
        FakeSMTP.log.append("login")
        if FakeSMTP.reject:
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def noop(self) -> tuple[int, bytes]:
        FakeSMTP.log.append("noop")
        return 250, b"ok"

    def send_message(self, *_: Any) -> None:  # pragma: no cover - a check must never send
        raise AssertionError("a connection check sent a message")


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    FakeSMTP.log, FakeSMTP.reject, FakeSMTP.unreachable = [], False, False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


EMAIL = {
    "kind": "email",
    "host": "mail.example.com",
    "from": "me@example.com",
    "recipients": {"me": "me@example.com"},
    "username": "me",
    "secret_ref": "env:X",
}


def test_the_mail_server_is_checked_without_sending(smtp: type[FakeSMTP]) -> None:
    checks.check_smtp(EMAIL, "pw-for-test")
    assert smtp.log == ["connect 587", "starttls", "login", "noop", "quit"]
    smtp.log.clear()
    checks.check_smtp({**EMAIL, "security": "ssl"}, "pw-for-test")
    assert smtp.log[0] == "connect 465" and "starttls" not in smtp.log


def test_mail_failures_are_plain_words(smtp: type[FakeSMTP]) -> None:
    smtp.reject = True
    with pytest.raises(SendError, match="rejected the login"):
        checks.check_smtp(EMAIL, "wrong")
    smtp.reject, smtp.unreachable = False, True
    with pytest.raises(SendError, match="could not be reached") as caught:
        checks.check_smtp(EMAIL, "pw")
    assert "mail.example.com" not in str(caught.value)
    with pytest.raises(SendError, match="this machine"):
        checks.check_smtp({**EMAIL, "security": "none"}, "pw")


# -- Cliq --------------------------------------------------------------------------------------------------


def test_a_cliq_address_is_checked_by_shape_and_never_echoed() -> None:
    good = "https://cliq.example.com/api/v2/channelsbyname/team/message?zapikey=" + "k" * 20
    assert checks.check_cliq(good) == {"ok": True, "notes": []}
    no_key = checks.check_cliq("https://cliq.example.com/api/v2/channelsbyname/team/message")
    assert no_key["ok"] and any("key" in n for n in no_key["notes"])
    bad = checks.check_cliq("http://cliq.example.com/x?zapikey=abc")
    assert not bad["ok"] and "https" in bad["notes"][0]
    dumped = json.dumps([checks.check_cliq(good), no_key, bad])
    assert good not in dumped and "cliq.example.com" not in dumped  # notes never repeat the address


# -- what the page remembers -------------------------------------------------------------------------------


def test_the_outcome_of_a_check_is_remembered_in_words_only(tmp_path: Path) -> None:
    checks.record(tmp_path, "me", ok=True, note="bot keel_helper_bot")
    checks.record(tmp_path, "mail", ok=False, note="the mail server rejected the login")
    seen = checks.last_checks(tmp_path)
    assert seen["me"]["ok"] is True and seen["mail"]["note"].startswith("the mail server")
    assert set(seen["me"]) == {"time", "ok", "note"}
    assert checks.last_checks(tmp_path / "nowhere") == {}


# -- the command line ------------------------------------------------------------------------------------


def test_the_command_line_checks_and_lists_chats_with_the_same_code(
    tmp_path: Path,
    telegram: tuple[FakeTelegram, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from keel.cli import main
    from keel.presets import install_tracker
    from keel.store import Workspace

    state, connector = telegram
    monkeypatch.setenv("KEEL_CLI_TOKEN", TOKEN)
    ws = Workspace.init(tmp_path / "p" / ".keel", "Cli")
    install_tracker(ws)
    document = {
        "schema_version": 0,
        "outbound": "off",
        "connectors": {
            "me": {**connector, "secret_ref": "env:KEEL_CLI_TOKEN", "chats": {"me": "42"}},
            "lost": {"kind": "cliq", "secret_ref": "env:KEEL_CLI_UNSET"},
        },
    }
    (ws.root / "local").mkdir(exist_ok=True)
    (ws.root / "local" / "connectors.json").write_text(json.dumps(document), encoding="utf-8")
    where = ["--workspace", str(ws.root)]
    reply(
        state,
        "getMe",
        200,
        {"ok": True, "result": {"id": 1, "first_name": "B", "username": "cli_bot"}},
    )

    assert main(["connectors", "check", "me", *where]) == 0
    assert "ok   me (telegram): bot @cli_bot" in capsys.readouterr().out
    assert (
        main(["connectors", "check", *where]) == 1
    )  # one of two fails: the missing secret, in words
    out = capsys.readouterr().out
    assert "FAIL lost (cliq)" in out and "KEEL_CLI_UNSET" in out and TOKEN not in out
    assert checks.last_checks(ws.root)["me"]["ok"] is True
    reply(
        state,
        "getUpdates",
        200,
        {
            "ok": True,
            "result": [
                {
                    "update_id": 1,
                    "message": {
                        "date": 5,
                        "chat": {"id": 77, "type": "private", "first_name": "Raj"},
                    },
                }
            ],
        },
    )
    assert main(["connectors", "chats", "me", *where]) == 0
    assert "77" in capsys.readouterr().out
    assert main(["connectors", "chats", "lost", *where]) == 1  # chats are for a Telegram connector
