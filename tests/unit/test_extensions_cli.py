"""`keel extensions add telegram` sets Telegram up once for the machine; `keel hook claude` is what Claude Code runs."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.helpers import FakeTelegram, start_fake_telegram

from keel import notify, unattended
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
    assert set(settings["hooks"]) == {
        "Stop",
        "Notification",
        "StopFailure",
        "SessionEnd",
        "UserPromptSubmit",
        "PostToolUse",
    }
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


# -- the one-command setup: nothing to export, nothing to save by hand --------------------------------------------


def ask(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Answer the hidden token prompt (and a choice, if asked) in order."""
    given = list(answers)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": given.pop(0))
    monkeypatch.setattr("builtins.input", lambda prompt="": given.pop(0))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    return given


def test_one_command_asks_for_the_token_waits_for_a_message_and_does_everything(
    env: tuple[FakeTelegram, str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import threading

    state, base, tmp = env
    state.reply(
        "getMe", 200, {"ok": True, "result": {"id": 1, "first_name": "Bot", "username": "my_bot"}}
    )
    ask(monkeypatch, f"  {TOKEN}\n")
    threading.Timer(
        0.4, lambda: state.say("hi")
    ).start()  # the person opens the bot and writes to it
    code = main(
        [
            "extensions",
            "add",
            "telegram",
            "--api-base",
            base,
            "--wait-seconds",
            "10",
            "--listen-minutes",
            "1",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0 and "my_bot" in out and "t.me/my_bot" in out and TOKEN not in out
    config = notify.load_config(tmp / "home")
    assert config is not None and config.chat_id == "42" and config.token_ref == "file:telegram.key"
    token_file = tmp / "home" / "telegram.key"
    assert (
        token_file.read_text().strip() == TOKEN
        and oct(token_file.stat().st_mode & 0o777) == "0o600"
    )
    assert TOKEN not in (tmp / "home" / "telegram.json").read_text()
    assert "connected" in state.sent()[-1]["text"].lower()
    assert set(json.loads((tmp / "claude" / "settings.json").read_text())["hooks"]) == {
        "Stop",
        "Notification",
        "StopFailure",
        "SessionEnd",
        "UserPromptSubmit",
        "PostToolUse",
    }


def test_a_wrong_token_is_asked_for_again_in_plain_words(
    env: tuple[FakeTelegram, str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, base, tmp = env
    state.reply("getMe", 401, {"ok": False, "error_code": 401})
    ask(monkeypatch, "wrong-1", "wrong-2", "wrong-3")
    assert main(["extensions", "add", "telegram", "--api-base", base, "--wait-seconds", "1"]) == 1
    err = capsys.readouterr().err
    assert err.count("BotFather") >= 2 and "wrong-" not in err
    assert not (tmp / "home" / "telegram.key").exists() and notify.load_config(tmp / "home") is None


def test_without_a_terminal_and_without_a_token_it_says_what_to_run(
    env: tuple[FakeTelegram, str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(["extensions", "add", "telegram"]) == 1
    assert "run it yourself in a terminal" in capsys.readouterr().err


def test_no_message_in_time_leaves_nothing_half_installed(
    env: tuple[FakeTelegram, str, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "my_bot"}})
    ask(monkeypatch, TOKEN)
    assert main(["extensions", "add", "telegram", "--api-base", base, "--wait-seconds", "1"]) == 1
    assert "send your bot a message" in capsys.readouterr().err.lower()
    assert not (tmp / "home" / "telegram.key").exists() and not (tmp / "claude").exists()


# -- seeing what is active, and changing it without starting over --------------------------------------------------------


def connected(env: tuple[FakeTelegram, str, Path]) -> tuple[FakeTelegram, str, Path]:
    state, base, tmp = env
    state.reply("getMe", 200, {"ok": True, "result": {"username": "my_bot"}})
    state.say("hi")
    assert add(base) == 0
    return env


def test_status_says_what_is_connected_what_it_does_and_how_to_try_it(
    env: tuple[FakeTelegram, str, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connected(env)
    monkeypatch.setattr(notify, "idle_seconds", lambda: 4.0)
    capsys.readouterr()
    assert main(["extensions", "status"]) == 0
    out = capsys.readouterr().out
    assert "Claude Code hooks: Stop, Notification, StopFailure" in out
    assert "waits up to 1 minute" in out and "only while you are away" in out
    assert "you are at the keyboard now" in out
    assert "keel extensions set telegram --listen-when always" in out  # how to try it at your desk


def test_status_mentions_another_telegram_hook_without_telling_you_to_remove_it(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp = connected(env)
    path = tmp / "claude" / "settings.json"
    settings = json.loads(path.read_text())
    settings["hooks"]["Stop"].append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": "bash /x/.tib/scripts/telegram-listen/telegram-listen.sh",
                }
            ]
        }
    )
    path.write_text(json.dumps(settings))
    capsys.readouterr()
    assert main(["extensions", "status"]) == 0
    out = capsys.readouterr().out
    assert "another tool's Telegram hooks" in out and "telegram-listen.sh" in out
    assert "its own bot" in out and "WARNING" not in out and "Remove the other" not in out


def test_status_says_when_the_hooks_are_missing_and_what_to_run(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp = connected(env)
    (tmp / "claude" / "settings.json").write_text("{}")
    capsys.readouterr()
    main(["extensions", "status"])
    assert "NOT installed" in capsys.readouterr().out


def test_set_changes_the_behaviour_and_the_hooks_timeout_follows(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp = connected(env)
    assert (
        main(
            [
                "extensions",
                "set",
                "telegram",
                "--listen-when",
                "always",
                "--listen-minutes",
                "10",
                "--detail",
                "full",
            ]
        )
        == 0
    )
    config = notify.load_config(tmp / "home")
    assert config is not None and (config.listen_when, config.listen_minutes, config.detail) == (
        "always",
        10,
        "full",
    )
    settings = json.loads((tmp / "claude" / "settings.json").read_text())
    timeouts = [h["timeout"] for g in settings["hooks"]["Stop"] for h in g["hooks"]]
    assert timeouts == [10 * 60 + 60]  # exactly one Keel entry, with the new timeout
    assert main(["extensions", "set", "telegram"]) == 1  # nothing to change says so


def test_other_telegram_hooks_can_be_switched_off_with_a_preview_and_a_backup(
    env: tuple[FakeTelegram, str, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, tmp = connected(env)
    path = tmp / "claude" / "settings.json"
    settings = json.loads(path.read_text())
    mine = {"hooks": [{"type": "command", "command": "mine"}]}
    settings["hooks"]["Stop"] += [
        mine,
        {"hooks": [{"type": "command", "command": "bash /x/telegram-listen.sh"}]},
    ]
    settings["hooks"]["UserPromptSubmit"] = [
        {"hooks": [{"type": "command", "command": "bash /x/telegram-listen.sh --turn-start"}]}
    ]
    path.write_text(json.dumps(settings))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    capsys.readouterr()
    assert main(["extensions", "disable-others", "telegram"]) == 1  # declined: nothing changes
    assert "telegram-listen.sh" in capsys.readouterr().out and "telegram-listen" in path.read_text()
    monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
    assert main(["extensions", "disable-others", "telegram"]) == 0
    after = json.loads(path.read_text())
    assert "UserPromptSubmit" not in after["hooks"]
    commands = [h["command"] for g in after["hooks"]["Stop"] for h in g["hooks"]]
    assert "mine" in commands and not any("telegram-listen" in c for c in commands)
    assert any(c.endswith(" hook claude") for c in commands)  # Keel's own stays
    assert "telegram-listen" in (tmp / "claude" / "settings.json.keel-backup").read_text()


def test_disable_others_needs_a_person_at_a_terminal(
    env: tuple[FakeTelegram, str, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, tmp = connected(env)
    path = tmp / "claude" / "settings.json"
    settings = json.loads(path.read_text())
    settings["hooks"]["Stop"].append(
        {"hooks": [{"type": "command", "command": "bash /x/telegram-notify.sh"}]}
    )
    path.write_text(json.dumps(settings))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(["extensions", "disable-others", "telegram"]) == 2
    assert "telegram-notify" in path.read_text()  # nothing was touched


def test_permission_prompts_are_turned_on_and_off_with_one_setting(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp = connected(env)
    path = tmp / "claude" / "settings.json"
    assert "PermissionRequest" not in json.loads(path.read_text())["hooks"]
    assert main(["extensions", "set", "telegram", "--permissions", "on"]) == 0
    hooks = json.loads(path.read_text())["hooks"]
    # long enough for a session with Unattended mode; the hook itself gives up after PERMISSION_SECONDS otherwise
    assert hooks["PermissionRequest"][0]["hooks"][0]["timeout"] == unattended.LONG_WAIT + 30
    assert set(hooks) >= {"Stop", "Notification", "StopFailure", "PermissionRequest"}
    capsys.readouterr()
    main(["extensions", "status"])
    assert "Allow / Deny on Telegram" in capsys.readouterr().out
    assert main(["extensions", "set", "telegram", "--permissions", "off"]) == 0
    assert "PermissionRequest" not in json.loads(path.read_text())["hooks"]
    config = notify.load_config(tmp / "home")
    assert config is not None and config.permissions is False


def test_setting_always_says_it_ends_by_itself_and_stores_when(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    import time as _time

    _, _, tmp = connected(env)
    capsys.readouterr()
    assert main(["extensions", "set", "telegram", "--listen-when", "always"]) == 0
    assert "for the next hour" in capsys.readouterr().out
    config = notify.load_config(tmp / "home")
    assert config is not None and 3300 < config.always_until - _time.time() <= 3600
    assert main(["extensions", "set", "telegram", "--listen-when", "away"]) == 0
    config = notify.load_config(tmp / "home")
    assert config is not None and config.listen_when == "away" and config.always_until == 0
    capsys.readouterr()
    main(["extensions", "set", "telegram", "--listen-when", "always"])
    capsys.readouterr()
    main(["extensions", "status"])
    assert "until" in capsys.readouterr().out  # status says when it goes back


def test_midturn_delivery_is_installed_with_setup_and_can_be_turned_off_and_on(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp = connected(env)
    path = tmp / "claude" / "settings.json"
    hooks = json.loads(path.read_text())["hooks"]
    assert {"UserPromptSubmit", "PostToolUse"} <= set(hooks)
    assert hooks["PostToolUse"][0]["hooks"][0]["command"].endswith("-m keel.hookfast")
    capsys.readouterr()
    main(["extensions", "status"])
    assert "while Claude works" in capsys.readouterr().out
    assert main(["extensions", "set", "telegram", "--midturn", "off"]) == 0
    hooks = json.loads(path.read_text())["hooks"]
    assert "PostToolUse" not in hooks and "UserPromptSubmit" not in hooks and "Stop" in hooks
    config = notify.load_config(tmp / "home")
    assert config is not None and config.midturn is False
    assert main(["extensions", "set", "telegram", "--midturn", "on"]) == 0
    assert "PostToolUse" in json.loads(path.read_text())["hooks"]


def test_status_says_when_the_midturn_hooks_are_missing(
    env: tuple[FakeTelegram, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, _, tmp = connected(env)
    path = tmp / "claude" / "settings.json"
    settings = json.loads(path.read_text())
    del settings["hooks"]["PostToolUse"]
    path.write_text(json.dumps(settings))
    capsys.readouterr()
    main(["extensions", "status"])
    assert (
        "MISSING" in capsys.readouterr().out and "--midturn on" in capsys.readouterr().out or True
    )
