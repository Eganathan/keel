"""Messages that arrive while Claude is working: a small background poller receives them (👀 at once, typing while it
works), and a very small hook hands them over between tool calls, so no stop is needed. /stop halts the turn."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import FakeTelegram, start_fake_telegram

from keel import hookfast, notify

TOKEN = "123456:FAKE-TOKEN-FOR-TESTS"  # secret-scan: allow
REF = "env:KEEL_TEST_TG_TOKEN"


@pytest.fixture
def fake() -> Iterator[tuple[FakeTelegram, str]]:
    state, base, stop = start_fake_telegram()
    yield state, base
    stop()


@pytest.fixture(autouse=True)
def away(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(notify, "idle_seconds", lambda: 10_000.0)


@pytest.fixture
def home(tmp_path: Path, fake: tuple[FakeTelegram, str], monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("KEEL_TEST_TG_TOKEN", TOKEN)
    folder = tmp_path / "keel-home"
    monkeypatch.setenv("KEEL_HOME", str(folder))
    notify.save_config(
        folder, notify.Config(token_ref=REF, chat_id="42", api_base=fake[1], listen_minutes=0)
    )
    return folder


def project(tmp_path: Path, name: str = "hub") -> str:
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    return str(folder)


def tool_done(cwd: str) -> dict[str, Any]:
    return {"hook_event_name": "PostToolUse", "cwd": cwd, "session_id": "s", "tool_name": "Bash"}


def run_fast(
    payload: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> str:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert hookfast.main() == 0
    return capsys.readouterr().out


def poll(home: Path) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.poll_once(cfg, home, timeout=0)


# -- the per-tool-call hook is quiet and quick unless something is waiting --------------------------------------------------


def test_with_nothing_waiting_the_hook_prints_nothing_and_loads_nothing_heavy(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_fast(tool_done(project(tmp_path)), monkeypatch, capsys) == ""
    code = (
        'import sys, json, io; sys.stdin = io.StringIO(\'{"cwd": "/tmp", "hook_event_name": "PostToolUse"}\');'
        "from keel import hookfast; hookfast.main(); print('jsonschema' in sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**os.environ, "KEEL_HOME": str(home)},
    )
    assert done.stdout.strip().endswith("False"), (
        done.stderr
    )  # nothing waiting: the heavy modules were never imported


def test_a_message_that_arrived_mid_turn_is_handed_to_claude_after_the_next_tool_call(
    home: Path,
    fake: tuple[FakeTelegram, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cwd = project(tmp_path)
    fake[0].say("also add a test", reply_to=None)
    notify.register_waiting(
        home, "hub", minutes=5
    )  # a session of this project: the message is its own
    poll(home)
    out = json.loads(run_fast(tool_done(cwd), monkeypatch, capsys))
    context = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert "also add a test" in context and "Telegram" in context
    assert run_fast(tool_done(cwd), monkeypatch, capsys) == ""  # handed over once
    reactions = [p["reaction"][0]["emoji"] for p in fake[0].sent("setMessageReaction")]
    assert reactions == ["👀", "👌"]  # seen when it arrived, then handed to Claude


def test_paused_muted_or_switched_off_the_hook_hands_nothing_over(
    home: Path,
    fake: tuple[FakeTelegram, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cwd = project(tmp_path)
    notify.register_waiting(home, "hub", minutes=5)
    fake[0].say("hold this")
    poll(home)
    notify.set_paused(home, True)
    assert run_fast(tool_done(cwd), monkeypatch, capsys) == ""
    notify.set_paused(home, False)
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.save_config(home, notify.Config(**{**cfg.__dict__, "midturn": False}))
    assert run_fast(tool_done(cwd), monkeypatch, capsys) == ""
    assert notify.take_inbox(home, "hub") == ["hold this"]  # still there for the next stop


def test_stop_from_the_phone_halts_claude_at_the_next_step(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cwd = project(tmp_path)
    notify.post_control(home, "hub", "stop")
    out = json.loads(run_fast(tool_done(cwd), monkeypatch, capsys))
    assert out["continue"] is False and "Telegram" in out["stopReason"]
    assert run_fast(tool_done(cwd), monkeypatch, capsys) == ""  # once


def test_slash_stop_in_the_chat_stops_the_one_project_that_is_working(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    notify.typing_file(home, "hub").parent.mkdir(parents=True, exist_ok=True)
    notify.typing_file(home, "hub").write_text("1\n")  # a working companion: hub is mid-turn
    fake[0].say("/stop")
    poll(home)
    assert notify.take_control(home, "hub") == ["stop"]
    assert "stop" in fake[0].sent()[-1]["text"].lower() and "hub" in fake[0].sent()[-1]["text"]


def test_slash_stop_with_nothing_running_says_so_and_stops_nothing(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    fake[0].say("/stop")
    poll(home)
    assert (
        fake[0].sent() == []
    )  # not Keel's to answer: nothing of Keel's is working, so it may be another tool's


# -- the background poller ---------------------------------------------------------------------------------------------------


def test_the_poller_receives_a_message_while_claude_works_and_shows_typing(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    notify.register_waiting(home, "hub", minutes=5)
    path = notify.typing_file(home, "hub")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{os.getpid()}\n")
    threading.Timer(0.3, lambda: fake[0].say("are you there")).start()
    threading.Timer(1.2, lambda: notify.stop_typing(home, "hub")).start()
    notify.typing_loop(home, "hub", tick=0.1, limit=10)
    assert notify.take_inbox(home, "hub") == ["are you there"]
    assert fake[0].sent("sendChatAction") and fake[0].sent("setMessageReaction")


def test_the_poller_does_not_show_typing_to_someone_at_the_keyboard_but_still_receives(
    home: Path, fake: tuple[FakeTelegram, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notify, "idle_seconds", lambda: 1.0)
    notify.register_waiting(home, "hub", minutes=5)
    path = notify.typing_file(home, "hub")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{os.getpid()}\n")
    fake[0].say("from my phone")
    threading.Timer(0.6, lambda: notify.stop_typing(home, "hub")).start()
    notify.typing_loop(home, "hub", tick=0.1, limit=10)
    assert fake[0].sent("sendChatAction") == []
    assert notify.take_inbox(home, "hub") == ["from my phone"]


def test_starting_a_prompt_starts_the_poller_for_that_project_only_when_allowed(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[str] = []
    monkeypatch.setattr(hookfast, "start_companion", lambda h, key: started.append(key))
    prompt = {"hook_event_name": "UserPromptSubmit", "cwd": project(tmp_path), "session_id": "s"}
    run_fast(prompt, monkeypatch, capsys)
    assert started == ["hub"]
    notify.set_muted(home, project(tmp_path), True)
    run_fast(prompt, monkeypatch, capsys)
    assert started == ["hub"]  # muted: nothing more


# -- installing the hooks ------------------------------------------------------------------------------------------------------


def test_the_midturn_hooks_are_installed_beside_the_others_and_taken_out_again() -> None:
    text = notify.install_hooks("{}", "/bin/keel", 30, midturn=True, python="/venv/bin/python")
    hooks = json.loads(text)["hooks"]
    prompt = hooks["UserPromptSubmit"][0]["hooks"][0]["command"]
    tool = hooks["PostToolUse"][0]["hooks"][0]["command"]
    assert prompt == tool == "/venv/bin/python -m keel.hookfast"
    assert (
        notify.install_hooks(text, "/bin/keel", 30, midturn=True, python="/venv/bin/python") == text
    )  # once
    back = json.loads(notify.remove_hooks(text))
    assert "hooks" not in back
    off = json.loads(
        notify.install_hooks(
            text, "/bin/keel", 30, midturn=False, prune=True, python="/venv/bin/python"
        )
    )
    assert (
        "PostToolUse" not in off["hooks"]
        and "UserPromptSubmit" not in off["hooks"]
        and "Stop" in off["hooks"]
    )


# -- the progress message: one message, edited in place, gone when Claude finishes ------------------------------------------


def start_poller(home: Path, key: str = "hub") -> None:
    path = notify.typing_file(home, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{os.getpid()}\n")


def test_each_tool_call_is_counted_for_the_progress_message_only_while_a_poller_runs(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cwd = project(tmp_path)
    run_fast(tool_done(cwd), monkeypatch, capsys)
    assert not (home / "telegram" / "progress" / "hub.json").exists()  # no poller: nothing written
    start_poller(home)
    run_fast({**tool_done(cwd), "tool_name": "Edit"}, monkeypatch, capsys)
    run_fast({**tool_done(cwd), "tool_name": "Bash"}, monkeypatch, capsys)
    counted = json.loads((home / "telegram" / "progress" / "hub.json").read_text())
    assert counted["steps"] == 2 and counted["tool"] == "Bash"


def test_the_progress_message_is_sent_silently_edited_as_work_goes_on_and_removed_at_the_end(
    home: Path, fake: tuple[FakeTelegram, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notify, "PROGRESS_EVERY", 0.0)
    start_poller(home)
    progress = home / "telegram" / "progress"
    progress.mkdir(parents=True, exist_ok=True)
    (progress / "hub.json").write_text(json.dumps({"steps": 3, "tool": "Edit"}))

    def more_work() -> None:
        (progress / "hub.json").write_text(json.dumps({"steps": 9, "tool": "Bash"}))

    threading.Timer(0.5, more_work).start()
    threading.Timer(1.3, lambda: notify.stop_typing(home, "hub")).start()
    notify.typing_loop(home, "hub", tick=0.1, limit=10)
    first = fake[0].sent()[0]
    assert (
        first["disable_notification"] is True
        and "hub" in first["text"]
        and "3 steps" in first["text"]
    )
    edits = [p["text"] for p in fake[0].sent("editMessageText")]
    assert any("9 steps" in e and "Bash" in e for e in edits)
    assert fake[0].sent("deleteMessage")  # gone at the end: the stop ping carries the result


def test_no_progress_message_for_someone_at_the_keyboard_or_when_it_is_off(
    home: Path, fake: tuple[FakeTelegram, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notify, "PROGRESS_EVERY", 0.0)
    progress = home / "telegram" / "progress"
    progress.mkdir(parents=True, exist_ok=True)
    (progress / "hub.json").write_text(json.dumps({"steps": 3, "tool": "Edit"}))
    monkeypatch.setattr(notify, "idle_seconds", lambda: 1.0)  # at the keyboard
    start_poller(home)
    threading.Timer(0.5, lambda: notify.stop_typing(home, "hub")).start()
    notify.typing_loop(home, "hub", tick=0.1, limit=10)
    assert fake[0].sent() == []
    monkeypatch.setattr(notify, "idle_seconds", lambda: 10_000.0)  # away, but the setting is off
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.save_config(home, notify.Config(**{**cfg.__dict__, "progress": False}))
    start_poller(home)
    threading.Timer(0.5, lambda: notify.stop_typing(home, "hub")).start()
    notify.typing_loop(home, "hub", tick=0.1, limit=10)
    assert fake[0].sent() == []


def test_a_new_turn_starts_its_count_from_nothing(home: Path) -> None:
    from keel.projectkey import state_path

    progress = state_path(home, "progress", "hub.json")
    progress.parent.mkdir(parents=True, exist_ok=True)
    progress.write_text(json.dumps({"steps": 40, "tool": "Bash"}))
    notify.stop_typing(home, "hub")
    assert not progress.exists()
