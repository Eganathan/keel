"""Unattended mode: who can turn it on, everything that ends it, what it reports and how long a permission waits. A
fake Telegram; no test reads this machine's battery or lid, or starts `caffeinate` or a watcher."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.helpers import FakeTelegram
from tests.unit.test_crew import ws  # noqa: F401
from tests.unit.test_crew_phone import phone, read, toasts  # noqa: F401
from tests.unit.test_notify import fake  # noqa: F401

from keel import crew, notify, unattended
from keel.errors import ValidationError
from keel.extensions_cli import allow_permission_buttons
from keel.store import Workspace
from keel.ui import unattended_api
from keel.unattended import Reading

PLUGGED = Reading(lid_closed=False, charging=True, battery=80)


@pytest.fixture(autouse=True)
def this_machine_is_never_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unattended, "reading", lambda: PLUGGED)
    monkeypatch.setattr(unattended, "lid_closed", lambda: False)
    monkeypatch.setattr(notify, "idle_seconds", lambda: 10_000.0)


def claude(home: Path, sid: str) -> None:
    unattended.saw(home, sid, "hub")
    unattended.turn_on(home, sid, {"kind": "claude", "label": f"Claude {sid}"}, PLUGGED)


def texts(fake_state: FakeTelegram) -> list[str]:
    return [p["text"] for p in fake_state.sent()]


def offs(fake_state: FakeTelegram) -> list[str]:
    return [t for t in texts(fake_state) if "is off" in t]


def test_it_needs_telegram_and_enough_battery(phone: Path, tmp_path: Path) -> None:  # noqa: F811
    entry = {"kind": "claude", "label": "x"}
    with pytest.raises(ValidationError, match="Telegram"):
        unattended.turn_on(tmp_path / "empty", "a", entry, PLUGGED)
    with pytest.raises(ValidationError, match="charger"):
        unattended.turn_on(phone, "a", entry, Reading(charging=False, battery=15))
    assert unattended.load(phone) is None
    unattended.turn_on(phone, "a", entry, Reading(charging=True, battery=15))
    assert unattended.chosen(phone, "a") and not unattended.chosen(phone, "b")


def test_it_ends_with_the_last_of_its_sessions(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    claude(phone, "a")
    since = unattended.load(phone)["since"]  # type: ignore[index]
    claude(phone, "b")
    assert unattended.load(phone)["since"] == since  # type: ignore[index]
    unattended.closed(phone, "a")
    assert unattended.tick(phone, PLUGGED) and not offs(fake[0])
    path = phone / "unattended" / "seen" / "b.json"
    old = time.time() - unattended.SILENT_SECONDS - 1
    os.utime(path, (old, old))
    assert not unattended.tick(phone, PLUGGED)
    assert offs(fake[0]) == ["⚪ Unattended mode is off: the last session ended."]
    claude(phone, "c")
    assert list(unattended.load(phone)["sessions"]) == ["c"]  # type: ignore[index]


def test_battery_warns_once_below_20_and_ends_at_15_without_a_charger(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    claude(phone, "a")

    def warnings() -> int:
        return sum("below 20%" in t for t in texts(fake[0]))

    assert unattended.tick(phone, Reading(charging=True, battery=20)) and not warnings()
    assert unattended.tick(phone, Reading(charging=True, battery=19)) and warnings() == 1
    assert unattended.tick(phone, Reading(charging=True, battery=14)) and warnings() == 1
    assert not unattended.tick(phone, Reading(charging=False, battery=15))
    assert "15% and not charging" in offs(fake[0])[0]


def test_it_ends_on_turn_off_after_12_hours_or_without_its_watcher(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    claude(phone, "a")
    assert not unattended.tick(phone, PLUGGED, time.time() + 12 * 3600 + 1)
    claude(phone, "a")
    later = time.time() + unattended.DEAD_SECONDS + 1
    with unattended.watcher_lock(phone):  # alive, only quiet: the computer had slept
        assert unattended.is_on(phone, later)
    assert unattended.is_on(phone) and not unattended.is_on(phone, later)
    claude(phone, "a")
    assert unattended.end(phone, "you turned it off") and not unattended.end(phone, "again")
    assert len(offs(fake[0])) == 3


def test_each_change_is_said_once_and_unknown_readings_say_nothing(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    unattended.saw(phone, "a", "hub")
    unattended.turn_on(phone, "a", {"kind": "claude", "label": "A"}, Reading())
    before = len(texts(fake[0]))
    unattended.tick(phone, Reading())
    assert len(texts(fake[0])) == before
    unattended.tick(phone, PLUGGED)
    gone = Reading(lid_closed=True, charging=False, battery=60)
    unattended.tick(phone, gone)
    unattended.tick(phone, gone)
    new = texts(fake[0])[before:]
    assert len(new) == 2 and "Lid closed (battery 60%)" in new[0] and "Unplugged" in new[1]


def test_opening_the_lid_again_is_said_once(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    unattended.saw(phone, "a", "hub")
    unattended.turn_on(phone, "a", {"kind": "claude", "label": "A"}, Reading())
    unattended.tick(phone, Reading(lid_closed=False))
    before = len(texts(fake[0]))
    unattended.tick(phone, Reading(lid_closed=True))
    unattended.tick(phone, Reading(lid_closed=False))
    unattended.tick(phone, Reading(lid_closed=False))
    new = texts(fake[0])[before:]
    assert len(new) == 2 and "Lid closed" in new[0] and "Lid opened" in new[1]


def test_a_crew_job_keeps_it_while_waiting_and_ends_it_when_over(
    ws: Workspace,  # noqa: F811
    phone: Path,  # noqa: F811
) -> None:
    entry = {"kind": "crew", "label": "three", "root": str(ws.root), "task": "three"}

    def on() -> bool:
        if unattended.load(phone) is None:
            unattended.turn_on(phone, "crew:three", entry, PLUGGED)
        return unattended.tick(phone, PLUGGED)

    assert on()  # queued
    for state in ("waiting", "approval", "limited"):
        crew.remember(ws.root, "three", status=state, question="?", resume_at=time.time() + 99)
        assert on()
    crew.remember(ws.root, "three", status="waiting", question=crew.STOPPED)
    assert not on()
    crew.remember(ws.root, "three", status="", question="")
    assert on()
    crew.discard(ws, "three")
    assert not unattended.tick(phone, PLUGGED)


def test_a_limited_job_whose_runner_is_gone_is_started_again(
    ws: Workspace,  # noqa: F811
    phone: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[str] = []
    monkeypatch.setattr(crew, "start", lambda _ws, item: started.append(item.id))
    crew.remember(ws.root, "three", status="limited", resume_at=time.time() - 120)
    entry = {"kind": "crew", "label": "three", "root": str(ws.root), "task": "three"}
    unattended.turn_on(phone, "crew:three", entry, PLUGGED)
    unattended.tick(phone, PLUGGED)
    assert started == ["three"]


def test_the_phone_can_turn_it_off_but_never_on(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    fake[0].tap("mode:00000000:on", message_id=1)
    fake[0].say("/unattended on")
    read(phone)
    assert unattended.load(phone) is None
    claude(phone, "a")
    token = unattended.load(phone)["token"]  # type: ignore[index]
    fake[0].say("/status")
    read(phone)
    status = fake[0].sent()[-1]
    assert "Claude a" in status["text"] and "battery 80%" in status["text"]
    assert status["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"mode:{token}:off"
    fake[0].tap("mode:deadbeef:off", message_id=1)  # from an earlier run of the mode
    read(phone)
    assert unattended.load(phone) is not None and "no longer live" in toasts(fake[0])[-1]
    fake[0].tap(f"mode:{token}:off", message_id=1)
    read(phone)
    assert unattended.load(phone) is None and "from your phone" in offs(fake[0])[0]


def permission(tmp_path: Path, sid: str) -> dict[str, Any]:
    folder = tmp_path / "hub"
    folder.mkdir(exist_ok=True)
    return {
        "hook_event_name": "PermissionRequest",
        "cwd": str(folder),
        "session_id": sid,
        "tool_name": "Bash",
        "tool_input": {"command": "ls"},
    }


def when_asked(fake_state: FakeTelegram, then: Any) -> threading.Thread:
    def wait() -> None:
        for _ in range(500):
            asked = [p for p in fake_state.sent() if "reply_markup" in p and "Bash" in p["text"]]
            if asked:
                then(asked[-1]["reply_markup"]["inline_keyboard"][0][1]["callback_data"])
                return
            time.sleep(0.01)

    thread = threading.Thread(target=wait)
    thread.start()
    return thread


def test_a_chosen_session_asks_on_the_phone_and_turn_off_hands_it_back(
    phone: Path,  # noqa: F811
    tmp_path: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    def ask(sid: str) -> Any:
        return notify.handle(permission(tmp_path, sid), phone, tick=0.02, permission_wait=5)

    assert ask("a") is None and not fake[0].sent()  # permission buttons are off, and not chosen
    claude(phone, "a")
    thread = when_asked(fake[0], lambda deny: fake[0].tap(deny, message_id=100))
    answer = ask("a")
    thread.join()
    assert answer["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    fake[0].calls.clear()
    thread = when_asked(fake[0], lambda _deny: unattended.end(phone, "you turned it off"))
    started = time.time()
    assert ask("a") is None and time.time() - started < 4
    thread.join()
    assert "Unattended mode is off" in fake[0].sent("editMessageText")[-1]["text"]


def test_opening_the_lid_hands_a_permission_back(
    phone: Path,  # noqa: F811
    tmp_path: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lid = iter([True, True])
    monkeypatch.setattr(unattended, "lid_closed", lambda: next(lid, False))
    monkeypatch.setattr(notify, "idle_seconds", lambda: 1.0)  # just typed, then closed the lid
    claude(phone, "a")
    assert notify.handle(permission(tmp_path, "a"), phone, tick=0.02, permission_wait=5) is None
    assert "You are back" in fake[0].sent("editMessageText")[-1]["text"]


def test_the_session_ends_when_it_closes_or_the_wait_runs_out(
    phone: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    claude(phone, "a")
    claude(phone, "b")
    notify.handle({"hook_event_name": "SessionEnd", "session_id": "a"}, phone)
    assert not unattended.chosen(phone, "a") and "a" not in unattended.claude_sessions(phone)
    stop = {**permission(tmp_path, "b"), "hook_event_name": "Stop"}
    notify.handle(stop, phone, tick=0.02, wait_minutes=0.01)
    assert unattended.load(phone) is None and "b" in unattended.claude_sessions(phone)


def test_the_hooks_wait_long_enough_and_notice_a_session_closing() -> None:
    old = {"type": "command", "command": "keel hook claude", "timeout": 330}
    before = json.dumps({"hooks": {"PermissionRequest": [{"hooks": [old]}]}})
    hooks = json.loads(notify.install_hooks(before, "keel", 30, permissions=True))["hooks"]
    assert hooks["PermissionRequest"][0]["hooks"][0]["timeout"] == unattended.LONG_WAIT + 30
    assert "SessionEnd" in hooks
    config = notify.Config(token_ref="env:X", chat_id="1")
    assert notify.hook_budget_seconds(config, "PermissionRequest") == 320
    assert notify.hook_budget_seconds(config, "PermissionRequest", True) > unattended.LONG_WAIT


def test_the_watcher_runs_until_it_ends_and_lets_go(
    phone: Path,  # noqa: F811
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    claude(phone, "a")
    held: list[str] = []
    seen = iter([PLUGGED, Reading(charging=False, battery=10)])
    clock = iter([1000.0, 1001.0, 1601.0, 1602.0])
    unattended._change(phone, since=1000.0)

    def hold() -> Any:
        held.append("held")
        return lambda: held.append("released")

    unattended.watch(phone, lambda: next(seen), hold, lambda: next(clock), lambda _s: None, wait=0)
    assert held == ["held", "released"] and unattended.load(phone) is None
    assert any("asleep for about 10 min" in t for t in texts(fake[0]))


def test_readings_come_from_what_each_system_says(tmp_path: Path) -> None:
    assert unattended.mac_lid('  "AppleClamshellState" = Yes\n') is True
    assert unattended.mac_lid("") is None
    on_battery = (
        "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t87%; discharging; 3:00"
    )
    assert unattended.mac_power(on_battery) == (False, 87)
    assert unattended.mac_power("Now drawing from 'AC Power'\n") == (True, None)
    for name, value in (
        ("proc/acpi/button/lid/LID0/state", "state:      closed"),
        ("sys/class/power_supply/AC/type", "Mains"),
        ("sys/class/power_supply/AC/online", "0"),
        ("sys/class/power_supply/BAT0/type", "Battery"),
        ("sys/class/power_supply/BAT0/capacity", "42"),
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(value + "\n")
    assert unattended.linux_reading(tmp_path) == Reading(True, False, 42)
    assert unattended.linux_reading(tmp_path / "empty") == Reading()


def test_a_settings_file_keel_cannot_change_stops_the_turn_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings.json"
    settings.write_text("not json")
    monkeypatch.setenv("KEEL_CLAUDE_SETTINGS", str(settings))
    with pytest.raises(ValidationError, match="phone"):
        allow_permission_buttons(notify.Config(token_ref="env:X", chat_id="1"))
    assert settings.read_text() == "not json"


def test_the_page_lists_sessions_and_only_its_click_turns_one_on(
    ws: Workspace,  # noqa: F811
    phone: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watchers: list[Path] = []
    allowed: list[notify.Config] = []
    monkeypatch.setattr(unattended, "start_watcher", watchers.append)
    monkeypatch.setattr(unattended_api, "allow_permission_buttons", allowed.append)
    state = SimpleNamespace(exists=True, workspace=lambda: ws)
    unattended.saw(phone, "abcdef123", "hub")
    listed = unattended_api.api_unattended(state, {}, {})
    ids = {s["id"] for s in listed["sessions"]}
    assert not listed["on"] and {"abcdef123", "crew:three"} <= ids
    assert "experimental" not in listed["supported"] and "lid closed" in listed["supported"]
    unattended_api.api_unattended_set(state, {}, {"id": "crew:three", "on": True})
    assert unattended.chosen(phone, "crew:three") and watchers and not allowed
    unattended_api.api_unattended_set(state, {}, {"id": "abcdef123", "on": True})
    assert allowed
    with pytest.raises(ValidationError):
        unattended_api.api_unattended_set(state, {}, {"id": "nope", "on": True})
    unattended_api.api_unattended_set(state, {}, {"id": "crew:three", "on": False})
    assert unattended_api.api_unattended(state, {}, {})["on"]
    unattended_api.api_unattended_off(state, {}, {})
    assert unattended.load(phone) is None
