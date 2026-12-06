"""`keel extensions add telegram` sets Telegram up once for the machine; `keel hook claude` is what Claude Code runs."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.helpers import FakeTelegram, start_fake_telegram

from keel import notify
from keel.cli import main

TOKEN = "123456:FAKE-TOKEN-FOR-TESTS"  # secret-scan: allow


@pytest.fixture
def env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[FakeTelegram, str, Path]]:
    state, base, stop = start_fake_telegram()
    monkeypatch.setenv("KEEL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KEEL_CLAUDE_SETTINGS", str(tmp_path / "claude" / "settings.json"))
    monkeypatch.setenv("KEEL_CLI_TG_TOKEN", TOKEN)
    monkeypatch.chdir(tmp_path)
    yield state, base, tmp_path
    stop()


def add(base: str, *extra: str) -> int:
    return main(
        [
            "extensions",
            "add",
            "telegram",
            "--token-env",
            "KEEL_CLI_TG_TOKEN",
            "--api-base",
            base,
            "--listen-minutes",
            "1",
            *extra,
        ]
    )


def test_adding_telegram_checks_the_bot_finds_the_chat_sends_a_test_and_installs_the_hooks(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    state, base, tmp = env
    state.reply(
        "getMe", 200, {"ok": True, "result": {"id": 1, "first_name": "Bot", "username": "my_bot"}}
    )
    state.say("hi")
    assert add(base) == 0
    out = capsys.readouterr().out
    assert "my_bot" in out and TOKEN not in out
    config = notify.load_config(tmp / "home")
    assert (
        config is not None
        and config.chat_id == "42"
        and config.token_ref == "env:KEEL_CLI_TG_TOKEN"
    )
    assert "connected" in state.sent()[-1]["text"].lower()
    settings = json.loads((tmp / "claude" / "settings.json").read_text())
    assert set(settings["hooks"]) == {"Stop", "Notification", "StopFailure"}
    assert (
        tmp / "claude" / "settings.json.keel-backup"
    ).exists() is False  # nothing to back up the first time


def test_an_existing_settings_file_is_backed_up_first(env: tuple[FakeTelegram, str, Path]) -> None:
    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "b"}})
    state.say("hi")
    (tmp / "claude").mkdir()
    (tmp / "claude" / "settings.json").write_text('{"model": "x"}')
    assert add(base) == 0
    assert (tmp / "claude" / "settings.json.keel-backup").read_text() == '{"model": "x"}'
    assert json.loads((tmp / "claude" / "settings.json").read_text())["model"] == "x"


def test_without_a_message_to_the_bot_it_says_what_to_do(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "b"}})
    assert add(base) == 1
    assert "send your bot a message" in capsys.readouterr().err.lower()
    assert notify.load_config(tmp / "home") is None and not (tmp / "claude").exists()


def test_a_chat_id_can_be_given_and_several_chats_need_it(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "b"}})
    state.say("a", chat=1)
    state.say("b", chat=2)
    assert add(base) == 1 and "--chat-id" in capsys.readouterr().err
    assert add(base, "--chat-id", "2") == 0
    config = notify.load_config(tmp / "home")
    assert config is not None and config.chat_id == "2"


def test_status_off_here_pause_and_remove(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "b"}})
    state.say("hi")
    add(base)
    capsys.readouterr()
    assert main(["extensions", "off", "telegram", "--here"]) == 0
    assert str(tmp.resolve()) in (notify.load_config(tmp / "home").muted)  # type: ignore[union-attr]
    assert main(["extensions", "on", "telegram", "--here"]) == 0
    assert main(["extensions", "pause"]) == 0 and notify.is_paused(tmp / "home")
    assert main(["extensions", "resume"]) == 0 and not notify.is_paused(tmp / "home")
    assert main(["extensions"]) == 0
    listed = capsys.readouterr().out
    assert "telegram" in listed and "installed" in listed
    assert main(["extensions", "remove", "telegram"]) == 0
    settings = json.loads((tmp / "claude" / "settings.json").read_text())
    assert "hooks" not in settings
    assert notify.load_config(tmp / "home") is None


def test_keel_hook_claude_reads_the_payload_from_stdin_and_prints_nothing_on_a_plain_stop(
    env: tuple[FakeTelegram, str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import io

    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "b"}})
    state.say("hi")
    add(base, "--listen-minutes", "0")
    capsys.readouterr()
    (tmp / "work").mkdir()
    payload = {"hook_event_name": "Stop", "cwd": str(tmp / "work")}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "claude"]) == 0
    assert capsys.readouterr().out == ""
    assert "work" in state.sent()[-1]["text"]
    state.say("@work do the next thing")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "claude"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["decision"] == "block" and "do the next thing" in printed["reason"]


def test_keel_hook_claude_never_fails_on_bad_input(
    env: tuple[FakeTelegram, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["hook", "claude"]) == 0


def test_esc_ends_a_waiting_hook_cleanly_and_leaves_nothing_behind(
    env: tuple[FakeTelegram, str, Path],
) -> None:
    """Pressing Esc in Claude Code stops the hook with SIGTERM: it must exit at once, say so, and not stay 'waiting'."""
    import os
    import signal
    import subprocess
    import sys
    import time

    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "b"}})
    state.say("hi")
    assert add(base, "--listen-when", "always", "--no-hooks") == 0
    (tmp / "work").mkdir()
    payload = json.dumps({"hook_event_name": "Stop", "cwd": str(tmp / "work"), "session_id": "x"})
    process = subprocess.Popen(
        [sys.executable, "-m", "keel", "hook", "claude"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env={**os.environ, "KEEL_HOME": str(tmp / "home")},
        text=True,
    )
    assert process.stdin is not None
    process.stdin.write(payload)
    process.stdin.close()
    waiting = tmp / "home" / "telegram" / "waiting" / "work.json"
    for _ in range(100):
        if waiting.exists():
            break
        time.sleep(0.05)
    assert waiting.exists(), "the hook never started waiting"
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=5) == 0
    assert not waiting.exists()
    assert "interrupted" in (tmp / "home" / "keel.log").read_text()
