"""Telegram for Claude Code, set up once for the machine: a ping when Claude stops, and a reply that continues the same
session. Addressing keeps a command inside the project it was meant for."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import FakeTelegram, start_fake_telegram

from keel import logbook, notify

TOKEN = "123456:FAKE-TOKEN-FOR-TESTS"  # secret-scan: allow
CHAT = "42"
REF = "env:KEEL_TEST_TG_TOKEN"


@pytest.fixture
def fake() -> Iterator[tuple[FakeTelegram, str]]:
    state, base, stop = start_fake_telegram()
    yield state, base
    stop()


@pytest.fixture(autouse=True)
def away(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests must not depend on whether someone is at this machine's keyboard right now."""
    monkeypatch.setattr(notify, "idle_seconds", lambda: 10_000.0)


@pytest.fixture
def home(tmp_path: Path, fake: tuple[FakeTelegram, str], monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("KEEL_TEST_TG_TOKEN", TOKEN)
    folder = tmp_path / "keel-home"
    notify.save_config(
        folder,
        notify.Config(token_ref=REF, chat_id=CHAT, api_base=fake[1], listen_minutes=0),
    )
    return folder


def project(tmp_path: Path, name: str) -> str:
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    return str(folder)


def stop(cwd: str, **extra: Any) -> dict[str, Any]:
    return {"hook_event_name": "Stop", "cwd": cwd, "session_id": "s", **extra}


def quick(
    home: Path, payload: dict[str, Any], minutes: float | None = None
) -> dict[str, Any] | None:
    return notify.handle(payload, home, tick=0.02, wait_minutes=minutes)


# -- configuration -----------------------------------------------------------------------------------------------


def test_the_config_keeps_a_reference_to_the_token_never_the_token(home: Path) -> None:
    text = (home / "telegram.json").read_text()
    assert "KEEL_TEST_TG_TOKEN" in text and TOKEN not in text
    assert oct((home / "telegram.json").stat().st_mode & 0o777) == "0o600"
    loaded = notify.load_config(home)
    assert loaded is not None and loaded.chat_id == CHAT and loaded.detail == "status"


def test_no_config_means_the_hook_does_nothing(tmp_path: Path) -> None:
    assert notify.handle(stop(project(tmp_path, "hub")), tmp_path / "empty") is None


def test_a_crew_agents_own_session_neither_pings_nor_waits(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_ACTOR", "crew")
    assert quick(home, stop(project(tmp_path, "hub")), minutes=1) is None
    assert not fake[0].calls


# -- the ping ------------------------------------------------------------------------------------------------------


def test_a_stop_pings_with_the_project_and_nothing_of_the_conversation(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub"), last_assistant_message="I changed the secret plan"))
    [sent] = fake[0].sent()
    assert sent["chat_id"] == CHAT and "hub" in sent["text"] and "✅" in sent["text"]
    assert "secret plan" not in sent["text"]  # status only by default


def test_the_full_reply_is_sent_only_when_asked_and_a_question_gets_its_own_mark(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.save_config(home, notify.Config(**{**cfg.__dict__, "detail": "full"}))
    quick(home, stop(project(tmp_path, "hub"), last_assistant_message="Which one do you want?"))
    [sent] = fake[0].sent()
    assert "Which one do you want?" in sent["text"] and "❓" in sent["text"]


def test_the_last_reply_is_read_from_the_transcript_when_the_payload_has_none(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.save_config(home, notify.Config(**{**cfg.__dict__, "detail": "full"}))
    transcript = tmp_path / "t.jsonl"
    lines = [
        {"type": "user", "message": {"role": "user", "content": "hi"}},
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "All done here."}],
            },
        },
    ]
    transcript.write_text("\n".join(json.dumps(x) for x in lines))
    quick(home, stop(project(tmp_path, "hub"), transcript_path=str(transcript)))
    assert "All done here." in fake[0].sent()[0]["text"]


def test_notifications_and_failures_have_their_own_pings(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = project(tmp_path, "hub")
    quick(
        home,
        {"hook_event_name": "Notification", "cwd": cwd, "message": "Claude needs your permission"},
    )
    quick(home, {"hook_event_name": "StopFailure", "cwd": cwd})
    first, second = fake[0].sent()
    assert "⏸" in first["text"] and "needs your permission" in first["text"]
    assert "⚠️" in second["text"]


def test_a_telegram_outage_never_breaks_the_hook(home: Path, tmp_path: Path) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.save_config(home, notify.Config(**{**cfg.__dict__, "api_base": "http://127.0.0.1:9"}))
    assert quick(home, stop(project(tmp_path, "hub"))) is None
    assert "could_not_be_reached" in (home / "keel.log").read_text()


def test_paused_and_muted_projects_stay_silent(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = project(tmp_path, "hub")
    notify.set_muted(home, cwd, True)
    quick(home, stop(cwd))
    assert fake[0].sent() == []
    notify.set_muted(home, cwd, False)
    notify.set_paused(home, True)
    quick(home, stop(cwd))
    assert fake[0].sent() == []
    notify.set_paused(home, False)
    quick(home, stop(cwd))
    assert len(fake[0].sent()) == 1


# -- a reply continues the session ----------------------------------------------------------------------------------


def test_a_reply_to_the_ping_comes_back_as_the_next_instruction(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = project(tmp_path, "hub")
    state = fake[0]
    state.say("run the tests", reply_to=101)  # the id the fake gives the first ping
    out = quick(home, stop(cwd), minutes=0.2)
    assert out is not None and out["decision"] == "block"
    assert "run the tests" in out["reason"] and "Telegram" in out["reason"]
    assert all(
        "passed on" not in p["text"] for p in state.sent()
    )  # shown by reactions, not by a message


def test_no_reply_in_time_leaves_the_session_alone(home: Path, tmp_path: Path) -> None:
    assert quick(home, stop(project(tmp_path, "hub")), minutes=0.02) is None


def test_messages_from_other_chats_are_ignored(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    fake[0].say("do something bad", chat=999, reply_to=101)
    assert quick(home, stop(project(tmp_path, "hub")), minutes=0.05) is None


# -- addressing ------------------------------------------------------------------------------------------------------


def test_a_reply_goes_to_the_project_that_sent_the_ping_even_when_another_waits(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    state = fake[0]
    quick(home, stop(project(tmp_path, "alpha")))  # message 101 is alpha's
    quick(home, stop(project(tmp_path, "beta")))  # message 102 is beta's
    state.say("for alpha", reply_to=101)
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    assert notify.take_inbox(home, "alpha") == ["for alpha"]
    assert notify.take_inbox(home, "beta") == []


def test_at_project_addresses_a_project_directly(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "alpha")))
    quick(home, stop(project(tmp_path, "beta")))
    fake[0].say("@beta check the docs")
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    assert notify.take_inbox(home, "beta") == ["check the docs"]


def test_an_unaddressed_message_goes_to_the_last_project_that_pinged(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "alpha")))
    quick(home, stop(project(tmp_path, "beta")))
    fake[0].say("and then?")
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    assert notify.take_inbox(home, "beta") == ["and then?"]


def test_with_several_sessions_waiting_an_unaddressed_message_asks_which(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "alpha")))
    for name in ("alpha", "beta"):
        notify.register_waiting(home, name, minutes=5)
    fake[0].say("hello?")
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    assert notify.take_inbox(home, "alpha") == [] and notify.take_inbox(home, "beta") == []
    asked = fake[0].sent()[-1]["text"]
    assert "@alpha" in asked and "@beta" in asked


def test_a_command_for_a_project_with_no_session_waits_for_its_next_stop(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = project(tmp_path, "hub")
    fake[0].say("@hub write the summary")
    out = quick(home, stop(cwd))  # the stop finds it in the inbox: no waiting needed
    assert out is not None and "write the summary" in out["reason"]


def test_only_a_live_session_counts_as_waiting(home: Path) -> None:
    notify.register_waiting(home, "ghost", minutes=5)
    path = home / "telegram" / "waiting" / "ghost.json"
    path.write_text(json.dumps({"pid": 2**30, "until": time.time() + 999}))  # no such process
    assert notify.waiting_projects(home) == []


# -- installing the hooks in the user's own Claude Code settings ----------------------------------------------------------


def test_the_hooks_are_added_once_beside_the_users_own(tmp_path: Path) -> None:
    existing = json.dumps(
        {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}}
    )
    text = notify.install_hooks(existing, "/bin/keel", listen_minutes=30)
    again = notify.install_hooks(text, "/bin/keel", listen_minutes=30)
    assert text == again
    settings = json.loads(text)
    assert settings["model"] == "x"
    stops = [h for g in settings["hooks"]["Stop"] for h in g["hooks"]]
    assert [h["command"] for h in stops] == ["mine", "/bin/keel hook claude"]
    assert stops[1]["timeout"] == 30 * 60 + 60
    assert {"Notification", "StopFailure"} <= set(settings["hooks"])


def test_removing_the_hooks_takes_only_keels_entries(tmp_path: Path) -> None:
    existing = json.dumps(
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}}
    )
    text = notify.remove_hooks(notify.install_hooks(existing, "/bin/keel", 5))
    settings = json.loads(text)
    assert settings["hooks"] == {"Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}


def test_a_settings_file_that_is_not_understood_is_never_overwritten() -> None:
    with pytest.raises(ValueError):
        notify.install_hooks("[1, 2]", "/bin/keel", 5)
    with pytest.raises(ValueError):
        notify.install_hooks("{not json", "/bin/keel", 5)


# -- not getting in the way: the hook must never hold a session hostage ------------------------------------------------


def use_config(home: Path, **changes: Any) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.save_config(home, notify.Config(**{**cfg.__dict__, **changes}))


def entries(home: Path) -> list[str]:
    return [
        f"{e.where} {e.what} " + " ".join(e.facts.values()).replace("_", " ")
        for e in logbook.Log(home / "keel.log").read()
    ]


def test_someone_at_the_keyboard_means_the_stop_does_not_wait(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_config(home, listen_minutes=5)
    monkeypatch.setattr(notify, "idle_seconds", lambda: 3.0)
    started = time.time()
    assert quick(home, stop(project(tmp_path, "hub"))) is None
    assert time.time() - started < 2  # it did not sit in the Stop hook
    assert len(fake[0].sent()) == 1  # but the ping went out
    assert any("not waiting" in line and "keyboard" in line for line in entries(home))


def test_the_wait_ends_the_moment_the_person_comes_back(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_config(home, listen_minutes=5)
    readings = iter([10_000.0, 10_000.0, 2.0])  # away when it starts, back a moment later
    monkeypatch.setattr(notify, "idle_seconds", lambda: next(readings, 2.0))
    started = time.time()
    assert quick(home, stop(project(tmp_path, "hub")), minutes=5) is None
    assert time.time() - started < 5
    assert notify.waiting_projects(home) == []
    assert any("came back" in line for line in entries(home))


def test_listen_when_always_ignores_whether_anyone_is_there(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_config(home, listen_minutes=5, listen_when="always", always_until=time.time() + 600)
    monkeypatch.setattr(notify, "idle_seconds", lambda: 1.0)
    fake[0].say("keep going", reply_to=101)
    out = quick(home, stop(project(tmp_path, "hub")), minutes=0.2)
    assert out is not None and "keep going" in out["reason"]


def tasks_dir(tmp_path: Path, session: str, age: float) -> Path:
    folder = tmp_path / "claude-501" / "-proj" / session / "tasks"
    folder.mkdir(parents=True)
    path = folder / "abc.output"
    path.write_text("still writing")
    stamp = time.time() - age
    import os

    os.utime(path, (stamp, stamp))
    return path


def test_background_work_in_this_session_means_the_stop_does_not_wait(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A blocked Stop hook holds back the reports of background agents and commands: the stuck-until-Esc bug."""
    use_config(home, listen_minutes=5)
    monkeypatch.setattr(notify, "TEMP_ROOTS", [tmp_path])
    tasks_dir(tmp_path, "sess-1", age=5)
    started = time.time()
    assert quick(home, stop(project(tmp_path, "hub"), session_id="sess-1")) is None
    assert time.time() - started < 2
    assert any("background" in line for line in entries(home))


def test_old_task_files_and_other_sessions_do_not_count(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notify, "TEMP_ROOTS", [tmp_path])
    tasks_dir(tmp_path, "sess-1", age=600)  # finished long ago
    tasks_dir(tmp_path, "sess-2", age=1)  # somebody else's
    assert notify.background_active({"session_id": "sess-1"}) is False
    assert notify.background_active({"session_id": "sess-2"}) is True
    assert notify.background_active({}) is False


def test_the_log_tells_what_happened_and_never_what_was_said(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, listen_minutes=5)
    fake[0].say("PRIVATE-WORDS please run it", reply_to=101)
    quick(home, stop(project(tmp_path, "hub"), last_assistant_message="PRIVATE-REPLY"), minutes=0.2)
    text = (home / "keel.log").read_text()
    assert "PRIVATE" not in text and TOKEN not in text
    story = " | ".join(entries(home))
    for step in ("hook Stop", "ping sent", "reply delivered"):
        assert step in story, story


def test_another_program_reading_the_same_bot_is_named_plainly(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    fake[0].reply("getUpdates", 409, {"ok": False, "error_code": 409, "description": "Conflict"})
    use_config(home, listen_minutes=5)
    assert quick(home, stop(project(tmp_path, "hub")), minutes=0.05) is None
    log = (home / "keel.log").read_text()
    assert "another_program" in log


def test_an_interrupt_while_waiting_leaves_nothing_behind(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None

    def interrupted(*_: Any, **__: Any) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(notify, "poll_once", interrupted)
    with pytest.raises(KeyboardInterrupt):
        notify.wait_for_reply(cfg, home, "hub", 5, tick=0.01)
    assert notify.waiting_projects(home) == []


def test_an_interrupt_while_the_wait_is_starting_leaves_nothing_behind(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Esc can arrive as soon as the session shows as waiting, while the Mac is still being held awake."""
    cfg = notify.load_config(home)
    assert cfg is not None

    def interrupted(_seconds: float) -> None:
        assert notify.waiting_projects(home) == ["hub"]
        raise KeyboardInterrupt

    monkeypatch.setattr(notify, "awake_seconds", lambda _config: 60)
    monkeypatch.setattr(notify, "hold_awake", interrupted)
    with pytest.raises(KeyboardInterrupt):
        notify.wait_for_reply(cfg, home, "hub", 5, tick=0.01)
    assert notify.waiting_projects(home) == []


def test_the_hook_is_given_a_budget_that_ends_before_claude_code_would_kill_it() -> None:
    cfg = notify.Config(token_ref="env:X", chat_id="1", listen_minutes=30)
    claude_timeout = 30 * 60 + 60
    assert notify.hook_budget_seconds(cfg) < claude_timeout - 5
    assert (
        notify.hook_budget_seconds(notify.Config(token_ref="env:X", chat_id="1", listen_minutes=0))
        <= 30
    )


def test_an_update_is_never_delivered_twice(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub")))
    fake[0].say("once", reply_to=101)
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.poll_once(cfg, home, timeout=0)
    notify.poll_once(cfg, home, timeout=0)
    assert notify.take_inbox(home, "hub") == ["once"]
    assert notify.take_inbox(home, "hub") == []


def test_a_token_pasted_with_stray_characters_is_cleaned_before_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for pasted in (f"  {TOKEN}\n", f'"{TOKEN}"', f"bot{TOKEN}", f"TELEGRAM_BOT_TOKEN={TOKEN}"):
        assert notify.clean_token(pasted) == TOKEN, pasted


def test_the_token_is_found_inside_whatever_was_pasted() -> None:
    junk = [
        f"\x1b[200~{TOKEN}\x1b[201~",  # a terminal's bracketed-paste markers
        f"export TELEGRAM_BOT_TOKEN='{TOKEN}'\n",
        f"https://api.telegram.org/bot{TOKEN}/getMe",
        f"​{TOKEN} ",  # an invisible space or two from a web page
        f"Use this token to access the HTTP API:\n{TOKEN}\nKeep your token secure",
    ]
    for pasted in junk:
        assert notify.clean_token(pasted) == TOKEN, repr(pasted)


def test_the_shape_of_a_token_can_be_said_without_saying_the_token() -> None:
    shape = notify.token_shape(TOKEN)
    assert "6 digits" in shape and "colon" in shape and TOKEN not in shape and "FAKE" not in shape
    assert "no colon" in notify.token_shape("abcdef")


def test_a_rejection_says_what_telegram_answered_and_the_shape_sent(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    fake[0].reply("getMe", 401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
    cfg = notify.load_config(home)
    assert cfg is not None
    with pytest.raises(Exception) as caught:
        notify.open_api(cfg, home).call("getMe", {})
    assert "Unauthorized" in str(caught.value) and TOKEN not in str(caught.value)


# -- the time-tested niceties: duration, limit icon, reaction, and saying so when it stops listening ----------------------


def transcript(tmp_path: Path, started_seconds_ago: int) -> str:
    import datetime as dt

    began = (dt.datetime.now(dt.UTC) - dt.timedelta(seconds=started_seconds_ago)).isoformat()
    lines = [
        {
            "type": "user",
            "timestamp": began,
            "message": {"role": "user", "content": "please do the thing"},
        },
        {
            "type": "assistant",
            "timestamp": began,
            "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        },
    ]
    path = tmp_path / "turn.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines))
    return str(path)


def test_the_header_says_how_long_the_turn_took(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub"), transcript_path=transcript(tmp_path, 4 * 60 + 5)))
    assert "· 4m ·" in fake[0].sent()[0]["text"]


def test_a_limit_error_gets_its_own_icon(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = project(tmp_path, "hub")
    quick(
        home,
        {"hook_event_name": "StopFailure", "cwd": cwd, "error": "rate limit reached, try later"},
    )
    assert "⏳" in fake[0].sent()[0]["text"] and "⚠️" not in fake[0].sent()[0]["text"]


def test_seen_then_handed_to_claude_shown_as_two_reactions_on_the_persons_own_message(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    fake[0].say("please continue", reply_to=101)
    out = quick(home, stop(project(tmp_path, "hub")), minutes=0.2)
    assert out is not None
    seen, handed = fake[0].sent("setMessageReaction")
    assert seen["chat_id"] == CHAT and seen["message_id"] == handed["message_id"] == 1001
    assert seen["reaction"] == [{"type": "emoji", "emoji": "👀"}]  # it arrived
    assert handed["reaction"] == [{"type": "emoji", "emoji": "👌"}]  # Claude has it
    assert all(
        "passed on" not in p["text"] for p in fake[0].sent()
    )  # no wording, only the reactions


def test_giving_up_is_said_out_loud_and_says_what_happens_to_later_messages(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, listen_minutes=5)
    assert quick(home, stop(project(tmp_path, "hub")), minutes=0.02) is None
    last = fake[0].sent()[-1]["text"]
    assert "stopped listening" in last and "hub" in last and "next stop" in last


def test_coming_back_to_the_keyboard_does_not_send_a_giving_up_message(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_config(home, listen_minutes=5)
    readings = iter([10_000.0, 10_000.0, 2.0])
    monkeypatch.setattr(notify, "idle_seconds", lambda: next(readings, 2.0))
    quick(home, stop(project(tmp_path, "hub")), minutes=5)
    assert all("stopped listening" not in p["text"] for p in fake[0].sent())


# -- /commands from the phone: local ones answered at once, others run as the project's own actions or commands ----------


def hub_with_workspace(tmp_path: Path) -> str:
    from keel import actions
    from keel.presets import install_tracker
    from keel.store import Workspace

    cwd = tmp_path / "hub"
    cwd.mkdir()
    ws = Workspace.init(cwd / ".keel", "Hub")
    install_tracker(ws)
    for todo, priority in (("later", "P2"), ("urgent", "P0"), ("soon", "P1")):
        from tests.helpers import make_item

        ws.add_item(
            make_item(
                todo,
                collection="todos",
                title=todo.title(),
                fields={"project": "hub", "priority": priority},
            )
        )
    folder = ws.root / "actions"
    folder.mkdir()
    (folder / "daily.md").write_text(
        "---\ntitle: Daily\ndescription: The focus.\ntier: read\nrun: daily.py\n---\nShow the focus as it is.\n"
    )
    (folder / "daily.py").write_text("print('{}')\n")
    actions.approve(ws.root, "daily", by="t")
    commands = cwd / ".claude" / "commands"
    commands.mkdir(parents=True)
    (commands / "sync.md").write_text(
        "---\ndescription: Sync the docs\n---\nCheck the docs against the code. Focus: $ARGUMENTS\n"
    )
    return str(cwd)


def ping_and_say(
    home: Path, fake: tuple[FakeTelegram, str], cwd: str, text: str, **kw: Any
) -> None:
    quick(home, stop(cwd))  # the ping teaches Keel where this project lives (message 101, 102...)
    fake[0].say(text, **kw)


def test_help_lists_what_can_be_run_without_waking_claude(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = hub_with_workspace(tmp_path)
    ping_and_say(home, fake, cwd, "/help", reply_to=101)
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    answer = fake[0].sent()[-1]["text"]
    assert "/daily" in answer and "/sync" in answer and "/todos" in answer and "/status" in answer
    assert notify.take_inbox(home, "hub") == []  # answered by Keel; Claude was not asked


def test_todos_shows_the_next_ones_with_the_most_urgent_first(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = hub_with_workspace(tmp_path)
    ping_and_say(home, fake, cwd, "/todos", reply_to=101)
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    answer = fake[0].sent()[-1]["text"]
    assert answer.index("urgent") < answer.index("soon") < answer.index("later")
    assert "P0" in answer


def test_status_says_what_the_machine_and_the_sessions_are_doing(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = hub_with_workspace(tmp_path)
    ping_and_say(home, fake, cwd, "/status", reply_to=101)
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    answer = fake[0].sent()[-1]["text"]
    assert "keyboard" in answer and "hub" in answer


def test_an_action_runs_as_a_command_and_claude_is_told_how(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = hub_with_workspace(tmp_path)
    ping_and_say(home, fake, cwd, "/daily now please", reply_to=101)
    out = quick(home, stop(cwd))
    assert out is not None
    reason = out["reason"]
    assert (
        "/daily" in reason
        and "run_action" in reason
        and "Show the focus as it is." in reason
        and "now please" in reason
    )


def test_a_project_command_file_is_used_with_its_arguments(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = hub_with_workspace(tmp_path)
    ping_and_say(home, fake, cwd, "/sync the api docs", reply_to=101)
    out = quick(home, stop(cwd))
    assert (
        out is not None and "Check the docs against the code. Focus: the api docs" in out["reason"]
    )


def test_an_unknown_command_is_answered_and_not_passed_to_claude(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    cwd = hub_with_workspace(tmp_path)
    ping_and_say(home, fake, cwd, "/nonsense", reply_to=101)
    notify.poll_once(notify.load_config(home), home, timeout=0)  # type: ignore[arg-type]
    assert "don't know /nonsense" in fake[0].sent()[-1]["text"]
    assert notify.take_inbox(home, "hub") == []


def test_keep_extends_a_wait_that_is_about_to_end(home: Path) -> None:
    notify.post_control(home, "hub", "keep")
    assert notify.take_control(home, "hub") == ["keep"]
    assert notify.take_control(home, "hub") == []


# -- Allow / Deny on permission prompts -----------------------------------------------------------------------------------


def permission(cwd: str, tool: str = "Bash", **tool_input: Any) -> dict[str, Any]:
    return {
        "hook_event_name": "PermissionRequest",
        "cwd": cwd,
        "session_id": "s",
        "tool_name": tool,
        "tool_input": tool_input or {"command": "rm -rf build"},
    }


def tap_later(
    fake: tuple[FakeTelegram, str], which: str, *, after: float = 0.3, chat: int = 42
) -> Any:
    import threading

    def press() -> None:
        card = fake[0].sent()[0]
        button = {
            b["text"]: b["callback_data"]
            for row in card["reply_markup"]["inline_keyboard"]
            for b in row
        }
        fake[0].tap(button[which], message_id=101, chat=chat)

    timer = threading.Timer(after, press)
    timer.start()
    return timer


def asks(home: Path, payload: dict[str, Any], seconds: float = 3.0) -> dict[str, Any] | None:
    return notify.handle(payload, home, tick=0.02, permission_wait=seconds)


def test_permission_prompts_stay_with_the_terminal_unless_turned_on(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    assert asks(home, permission(project(tmp_path, "hub"))) is None
    assert fake[0].sent() == []


def test_allow_on_the_phone_answers_claude_code_with_allow(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, permissions=True)
    tap_later(fake, "✅ Allow")
    out = asks(home, permission(project(tmp_path, "hub")))
    assert out == {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "allow"},
        }
    }
    card = fake[0].sent()[0]["text"]
    assert "hub" in card and "Bash" in card and "rm -rf build" in card
    assert fake[0].sent("answerCallbackQuery") and fake[0].sent(
        "editMessageText"
    )  # the buttons are closed


def test_deny_says_so_to_claude(home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path) -> None:
    use_config(home, permissions=True)
    tap_later(fake, "❌ Deny")
    out = asks(home, permission(project(tmp_path, "hub")))
    assert out is not None
    decision = out["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny" and "Telegram" in decision["message"]


def test_a_tap_from_another_chat_decides_nothing_and_the_wait_falls_back_to_the_terminal(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, permissions=True)
    tap_later(fake, "✅ Allow", chat=999)
    assert asks(home, permission(project(tmp_path, "hub")), seconds=1.0) is None
    assert any("expired" in p["text"] for p in fake[0].sent("editMessageText"))


def test_nobody_answering_never_allows_anything(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, permissions=True)
    assert asks(home, permission(project(tmp_path, "hub")), seconds=0.3) is None


def test_at_the_keyboard_the_normal_prompt_is_left_alone(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_config(home, permissions=True)
    monkeypatch.setattr(notify, "idle_seconds", lambda: 2.0)
    assert asks(home, permission(project(tmp_path, "hub"))) is None
    assert fake[0].sent() == []


def test_coming_back_while_waiting_hands_the_prompt_back_to_the_terminal(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_config(home, permissions=True)
    readings = iter([10_000.0, 10_000.0, 2.0])
    monkeypatch.setattr(notify, "idle_seconds", lambda: next(readings, 2.0))
    assert asks(home, permission(project(tmp_path, "hub")), seconds=5.0) is None
    assert any("terminal" in p["text"] for p in fake[0].sent("editMessageText"))


def test_a_decision_is_used_once(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, permissions=True)
    tap_later(fake, "✅ Allow")
    asks(home, permission(project(tmp_path, "hub")))
    cfg = notify.load_config(home)
    assert cfg is not None
    before = len(fake[0].sent("answerCallbackQuery"))
    button = fake[0].sent()[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    fake[0].tap(button, message_id=101)  # pressed again after it was settled
    notify.poll_once(cfg, home, timeout=0)
    assert (
        len(fake[0].sent("answerCallbackQuery")) == before + 1
    )  # answered ("already settled"), nothing decided
    assert not list((home / "telegram" / "perm").glob("*.json"))


def test_the_permission_hook_is_installed_only_when_asked() -> None:
    off = json.loads(notify.install_hooks("{}", "/bin/keel", 30))
    on = json.loads(notify.install_hooks("{}", "/bin/keel", 30, permissions=True))
    assert "PermissionRequest" not in off["hooks"]
    timeout = on["hooks"]["PermissionRequest"][0]["hooks"][0]["timeout"]
    assert timeout > notify.PERMISSION_SECONDS
    back = json.loads(
        notify.install_hooks(json.dumps(on), "/bin/keel", 30, permissions=False, prune=True)
    )
    assert "PermissionRequest" not in back["hooks"]


def test_zero_is_kept_in_the_config_not_mistaken_for_unset(home: Path) -> None:
    use_config(home, listen_minutes=0, permissions=True)
    cfg = notify.load_config(home)
    assert cfg is not None and cfg.listen_minutes == 0 and cfg.permissions is True
    use_config(home, permissions=False)
    assert notify.load_config(home).permissions is False  # type: ignore[union-attr]


# -- accept only what is Keel's, skip the rest and leave it for whoever it is for ------------------------------------------


def poll(home: Path) -> None:
    cfg = notify.load_config(home)
    assert cfg is not None
    notify.poll_once(cfg, home, timeout=0)


def stored_offset(home: Path) -> int:
    path = home / "telegram" / "offset.json"
    return int(json.loads(path.read_text()).get("offset", 0)) if path.exists() else 0


def test_a_message_nobody_at_keel_is_waiting_for_is_skipped_not_claimed(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    fake[0].say("some other tool's command")  # no ping was sent and no session waits: not Keel's
    poll(home)
    assert fake[0].sent() == [] and notify.take_inbox(home, "hub") == []


def test_a_skipped_message_is_not_confirmed_so_its_owner_can_still_read_it(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    fake[0].say("not for keel")
    poll(home)
    assert stored_offset(home) <= 1  # Telegram would drop it for everyone once Keel confirmed it


def test_a_skipped_message_older_than_the_window_is_let_go(
    home: Path, fake: tuple[FakeTelegram, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notify, "SKIP_KEEP_SECONDS", 0)
    fake[0].say("old and nobody's")
    poll(home)
    assert stored_offset(home) == 2


def test_what_follows_a_skipped_message_is_handled_once_not_every_poll(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub")))  # ping 101: hub is Keel's now
    fake[0].say("belongs to another tool", chat=999)
    fake[0].say("for hub", reply_to=101)
    poll(home)
    poll(home)
    poll(home)
    assert notify.take_inbox(home, "hub") == ["for hub"]


def test_a_message_sent_before_a_session_waits_becomes_its_own_once_one_does(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    fake[0].say("run the tests")
    poll(home)
    assert notify.take_inbox(home, "hub") == []
    notify.register_waiting(home, "hub", minutes=5)
    poll(home)
    assert notify.take_inbox(home, "hub") == ["run the tests"]


def test_an_at_name_for_a_project_keel_does_not_know_is_skipped(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    fake[0].say("@stranger do a thing")
    poll(home)
    assert fake[0].sent() == []


def test_an_unknown_command_is_answered_only_when_it_was_addressed_to_keel(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(
        home, stop(project(tmp_path, "hub"))
    )  # a recent ping, so an unaddressed message is not skipped by time
    before = len(fake[0].sent())
    fake[0].say("/someone-elses-command")  # unaddressed: leave it alone
    poll(home)
    assert len(fake[0].sent()) == before
    fake[0].say("/nonsense", reply_to=101)  # a reply to a Keel message is addressed to Keel
    poll(home)
    assert "don't know /nonsense" in fake[0].sent()[-1]["text"]


def test_local_commands_are_not_taken_from_another_tool_by_guesswork(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub")))
    before = len(fake[0].sent())
    fake[0].say("/status")  # no reply, no @project, nobody waiting: could be any tool's /status
    poll(home)
    assert len(fake[0].sent()) == before
    fake[0].say("/status", reply_to=101)
    poll(home)
    assert len(fake[0].sent()) == before + 1


# -- the typing indicator while Claude works -----------------------------------------------------------------------------


def test_typing_starts_after_a_reply_is_handed_over_and_stops_with_the_next_hook_run(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[str] = []
    monkeypatch.setattr(notify, "start_typing", lambda h, key: started.append(key))
    fake[0].say("go on", reply_to=101)
    assert quick(home, stop(project(tmp_path, "hub")), minutes=0.2) is not None
    assert started == ["hub"]
    notify.typing_file(home, "hub").parent.mkdir(parents=True, exist_ok=True)
    notify.typing_file(home, "hub").write_text("12345\n")
    quick(home, stop(project(tmp_path, "hub")))  # Claude's next stop: the work is over
    assert not notify.typing_file(home, "hub").exists()


def test_the_typing_loop_keeps_sending_until_it_is_told_to_stop(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    import os
    import threading

    path = notify.typing_file(home, "hub")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{os.getpid()}\n")  # this process stands for the loop's own process
    threading.Timer(0.25, lambda: notify.stop_typing(home, "hub")).start()
    notify.typing_loop(home, "hub", tick=0.05, limit=5)
    actions = [p["action"] for p in fake[0].sent("sendChatAction")]
    assert len(actions) >= 2 and set(actions) == {"typing"}


def test_a_typing_loop_gives_up_by_itself_and_a_replaced_one_stops(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    import os

    path = notify.typing_file(home, "hub")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("999999\n")  # a newer loop owns the file
    notify.typing_loop(home, "hub", tick=0.05, limit=5)
    assert fake[0].sent("sendChatAction") == []
    path.write_text(f"{os.getpid()}\n")
    notify.typing_loop(home, "hub", tick=0.05, limit=0.12)  # the time limit ends it
    assert not path.exists()


# -- Markdown in a reply is shown as formatting, not as symbols ------------------------------------------------------------


def test_a_full_reply_goes_out_as_formatted_text_with_a_bold_header(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, detail="full")
    quick(
        home, stop(project(tmp_path, "hub"), last_assistant_message="All **done**: see `keel log`.")
    )
    [sent] = fake[0].sent()
    assert sent["parse_mode"] == "HTML"
    assert (
        sent["text"].startswith("<b>✅ hub")
        and "All <b>done</b>: see <code>keel log</code>." in sent["text"]
    )
    assert "**" not in sent["text"]


def test_if_telegram_refuses_the_formatting_the_message_is_sent_again_as_plain_text(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    use_config(home, detail="full")
    fake[0].reply(
        "sendMessage", 400, {"ok": False, "error_code": 400, "description": "can't parse entities"}
    )
    quick(home, stop(project(tmp_path, "hub"), last_assistant_message="**x**"))
    tries = fake[0].sent()  # both attempts reached Telegram: the formatted one, then the plain one
    assert len(tries) == 2 and tries[0]["parse_mode"] == "HTML" and "parse_mode" not in tries[1]
    assert "**x**" in tries[1]["text"] or "x" in tries[1]["text"]


def test_a_status_only_ping_stays_plain_text(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub")))
    [sent] = fake[0].sent()
    assert "parse_mode" not in sent and "<" not in sent["text"]


# -- "always" is for testing at the desk: it must not be able to stay on --------------------------------------------------


def test_always_without_an_end_time_counts_as_away(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A config left on "always" (as older versions wrote it) must stop holding the terminal."""
    use_config(home, listen_when="always")  # no end time
    cfg = notify.load_config(home)
    assert cfg is not None
    monkeypatch.setattr(notify, "idle_seconds", lambda: 2.0)  # someone is at the keyboard
    assert notify.effective_listen_when(cfg) == "away" and notify.person_is_here(cfg) is True


def test_always_lasts_until_its_end_time_and_then_goes_back_to_away(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(notify, "idle_seconds", lambda: 2.0)
    use_config(home, listen_when="always", always_until=time.time() + 600)
    cfg = notify.load_config(home)
    assert cfg is not None and notify.effective_listen_when(cfg) == "always"
    assert (
        notify.person_is_here(cfg) is False
    )  # at the keyboard, but "always" is on: it still waits
    use_config(home, always_until=time.time() - 1)
    cfg = notify.load_config(home)
    assert (
        cfg is not None
        and notify.effective_listen_when(cfg) == "away"
        and notify.person_is_here(cfg) is True
    )


# -- a hook that is already waiting follows the settings as they change ------------------------------------------------------


def test_switching_to_away_ends_a_wait_that_began_on_always(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    use_config(home, listen_minutes=5, listen_when="always", always_until=time.time() + 600)
    monkeypatch.setattr(notify, "idle_seconds", lambda: 2.0)  # the person is at the keyboard
    threading.Timer(0.4, lambda: use_config(home, listen_when="away", always_until=0.0)).start()
    started = time.time()
    assert quick(home, stop(project(tmp_path, "hub")), minutes=5) is None
    assert time.time() - started < 5  # it let go as soon as the setting changed, no Esc needed
    assert notify.waiting_projects(home) == []


def test_pausing_ends_a_wait_that_is_in_progress(home: Path, tmp_path: Path) -> None:
    import threading

    use_config(home, listen_minutes=5)
    threading.Timer(0.4, lambda: notify.set_paused(home, True)).start()
    started = time.time()
    assert quick(home, stop(project(tmp_path, "hub")), minutes=5) is None
    assert time.time() - started < 5


# -- a plain message belongs to the project you were looking at when you wrote it -----------------------------------------


def write_pings(home: Path, pings: list[tuple[float, str]]) -> None:
    folder = home / "telegram"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "pings.json").write_text(json.dumps({"pings": [[t, k] for t, k in pings]}))


def test_a_plain_message_goes_to_the_project_that_pinged_last_before_it_was_written(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    now = time.time()
    write_pings(home, [(now - 300, "alpha"), (now - 120, "beta"), (now - 5, "alpha")])
    fake[0].say("what about the docs?", at=now - 200)  # written after alpha's ping, before beta's
    poll(home)
    assert notify.take_inbox(home, "alpha") == ["what about the docs?"]
    assert notify.take_inbox(home, "beta") == []


def test_a_ping_that_came_after_the_message_does_not_claim_it(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    """The session that stops first must not collect messages meant for the one the person was looking at."""
    now = time.time()
    write_pings(
        home, [(now - 100, "hub"), (now - 3, "keel")]
    )  # keel pinged just now, while the backlog is read
    fake[0].say("for hub, I think", at=now - 60)
    poll(home)
    assert notify.take_inbox(home, "keel") == [] and notify.take_inbox(home, "hub") == [
        "for hub, I think"
    ]


def test_a_message_older_than_any_ping_or_the_window_is_not_guessed_at(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    now = time.time()
    write_pings(home, [(now - 7200, "alpha")])  # two hours ago: outside the window
    fake[0].say("hello", at=now - 60)
    write_pings(
        home, [(now - 7200, "alpha"), (now - 30, "beta")]
    )  # beta pinged only after the message
    poll(home)
    assert notify.take_inbox(home, "alpha") == [] and notify.take_inbox(home, "beta") == []


# -- keeping the Mac awake while a reply is awaited, and saying so when it slept ----------------------------------------------


class Held:
    """Stands in for the `caffeinate` process."""

    def __init__(self, seconds: float, log: list[str]) -> None:
        self.seconds, self.log = seconds, log
        log.append(f"hold {seconds}")

    def release(self) -> None:
        self.log.append("release")


def track_awake(monkeypatch: pytest.MonkeyPatch, seconds: float = 30.0) -> list[str]:
    log: list[str] = []
    monkeypatch.setattr(notify, "hold_awake", lambda s: Held(s, log))
    monkeypatch.setattr(
        notify, "awake_seconds", lambda config: seconds if config.awake_minutes else 0
    )
    return log


def test_the_mac_is_held_awake_while_waiting_and_let_go_at_the_end(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = track_awake(monkeypatch)
    use_config(home, listen_minutes=5, awake_minutes=10)
    quick(home, stop(project(tmp_path, "hub")), minutes=0.03)
    assert log[0].startswith("hold") and log[-1] == "release"


def test_when_the_awake_window_ends_it_says_so_and_lets_the_mac_sleep(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = track_awake(monkeypatch, seconds=0.3)
    use_config(home, listen_minutes=5, awake_minutes=1)
    quick(home, stop(project(tmp_path, "hub")), minutes=0.1)  # waits six seconds
    said = [p["text"] for p in fake[0].sent() if "sleep" in p["text"]]
    assert len(said) == 1 and "/keep" in said[0]
    assert log.count("release") >= 1


def test_keep_from_the_phone_holds_the_mac_awake_again(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    log = track_awake(monkeypatch, seconds=0.2)
    use_config(home, listen_minutes=5, awake_minutes=1)
    threading.Timer(1.0, lambda: notify.post_control(home, "hub", "keep")).start()
    quick(home, stop(project(tmp_path, "hub")), minutes=0.06)
    assert sum(1 for line in log if line.startswith("hold")) >= 2


def test_with_awake_minutes_zero_nothing_is_held(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = track_awake(monkeypatch)
    use_config(home, listen_minutes=5, awake_minutes=0)
    quick(home, stop(project(tmp_path, "hub")), minutes=0.03)
    assert log == []


def test_the_lid_closing_and_opening_during_a_wait_is_said_once_each(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from keel import unattended

    track_awake(monkeypatch)
    use_config(home, listen_minutes=5, awake_minutes=1)
    seen = [False, True, True, False]
    monkeypatch.setattr(unattended, "lid_closed", lambda: seen.pop(0) if seen else False)
    monkeypatch.setattr(notify, "LID_SECONDS", 0)
    quick(home, stop(project(tmp_path, "hub")), minutes=0.1)
    said = [p["text"] for p in fake[0].sent() if "lid" in p["text"].lower()]
    assert len(said) == 2 and "closed" in said[0] and "opened" in said[1]


def test_with_the_keep_awake_off_switch_the_lid_is_not_watched(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from keel import unattended

    track_awake(monkeypatch)
    use_config(home, listen_minutes=5, awake_minutes=0)
    asked: list[int] = []
    monkeypatch.setattr(unattended, "lid_closed", lambda: asked.append(1))
    monkeypatch.setattr(notify, "LID_SECONDS", 0)
    quick(home, stop(project(tmp_path, "hub")), minutes=0.03)
    assert asked == []


def test_a_long_gap_between_checks_is_reported_as_the_mac_having_slept(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track_awake(monkeypatch)
    use_config(home, listen_minutes=5, awake_minutes=0)
    monkeypatch.setattr(notify, "SLEEP_GAP_SECONDS", 0.2)
    real = notify.poll_once
    calls = {"n": 0}

    def slow(*args: Any, **kwargs: Any) -> bool:
        calls["n"] += 1
        if (
            calls["n"] == 2
        ):  # the first poll is the backlog read before waiting; the second is inside the wait
            time.sleep(0.6)  # the Mac "sleeps" between two checks of the wait
        return real(*args, **kwargs)

    monkeypatch.setattr(notify, "poll_once", slow)
    quick(home, stop(project(tmp_path, "hub")), minutes=0.1)
    assert any("asleep" in p["text"] for p in fake[0].sent())


def test_no_caffeinate_means_waiting_works_all_the_same(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert notify.hold_awake(30) is None
    use_config(home, listen_minutes=5, awake_minutes=10)
    assert quick(home, stop(project(tmp_path, "hub")), minutes=0.03) is None


# -- readable in the terminal, and short names on the phone -----------------------------------------------------------------


def test_a_reply_handed_to_claude_also_shows_a_plain_line_in_the_terminal(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    fake[0].say("Push", reply_to=101)
    out = quick(home, stop(project(tmp_path, "hub")), minutes=0.2)
    assert out is not None and out["decision"] == "block"
    assert (
        out["systemMessage"].startswith("📲")
        and "hub" in out["systemMessage"]
        and "Push" in out["systemMessage"]
    )


def test_a_short_unique_name_addresses_a_project(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "ek-commandcenter")))
    quick(home, stop(project(tmp_path, "keel")))
    fake[0].say("@ek check the tools site")
    fake[0].say("@kee and this one")
    poll(home)
    assert notify.take_inbox(home, "ek-commandcenter") == ["check the tools site"]
    assert notify.take_inbox(home, "keel") == ["and this one"]


def test_an_ambiguous_short_name_asks_instead_of_guessing(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "keel")))
    quick(home, stop(project(tmp_path, "keel-site")))
    fake[0].say("@kee do it")
    poll(home)
    asked = fake[0].sent()[-1]["text"]
    assert "@keel" in asked and "@keel-site" in asked and "more than one" in asked
    assert notify.take_inbox(home, "keel") == [] and notify.take_inbox(home, "keel-site") == []


def test_projects_lists_the_names_keel_knows_and_what_each_is_doing(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    quick(home, stop(project(tmp_path, "hub")), minutes=0)
    notify.typing_file(home, "hub").parent.mkdir(parents=True, exist_ok=True)
    notify.typing_file(home, "hub").write_text("1\n")
    quick(home, stop(project(tmp_path, "docs")))
    notify.typing_file(home, "hub").write_text("1\n")  # hub is working again
    fake[0].say("/projects", reply_to=101)
    poll(home)
    answer = fake[0].sent()[-1]["text"]
    assert "@hub" in answer and "working" in answer and "@docs" in answer
