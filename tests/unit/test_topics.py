"""One topic per project: link a group with a one-time code; pings go to the project's topic and a reply there goes to
that project, with no @name. Only the owner's own messages count, and a private chat keeps working."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import FakeTelegram, start_fake_telegram

from keel import notify
from keel.cli import main

TOKEN = "123456:FAKE-TOKEN-FOR-TESTS"  # secret-scan: allow
REF = "env:KEEL_TEST_TG_TOKEN"
GROUP = -1001234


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


def config(home: Path) -> notify.Config:
    cfg = notify.load_config(home)
    assert cfg is not None
    return cfg


def poll(home: Path) -> None:
    notify.poll_once(config(home), home, timeout=0)


def linked(home: Path, fake: FakeTelegram) -> str:
    fake.make_group_ready()
    code = notify.start_link(home)
    fake.say(f"/link {code}", chat=GROUP)
    poll(home)
    assert config(home).group_id == str(GROUP)
    return code


def inbox(home: Path, key: str) -> list[dict[str, Any]]:
    return notify.take_inbox_items(home, key)


# -- linking ------------------------------------------------------------------------------------------------------------


def test_the_right_code_in_a_forum_group_links_it_and_says_so_there(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    last = state.sent()[-1]
    assert last["chat_id"] == str(GROUP) and "Linked" in last["text"]
    assert not notify._state(home, notify.LINK_FILE).exists()  # one use only


def test_the_code_is_only_a_hash_on_disk(home: Path) -> None:
    code = notify.start_link(home)
    assert code not in notify._state(home, notify.LINK_FILE).read_text()


@pytest.mark.parametrize(
    "what",
    ["wrong-code", "someone-else", "private-chat", "expired", "no-code-asked"],
)
def test_nothing_links_and_the_group_learns_nothing_otherwise(
    home: Path, fake: tuple[FakeTelegram, str], what: str
) -> None:
    state, _ = fake
    state.make_group_ready()
    code = notify.start_link(home) if what != "no-code-asked" else "123456"
    if what == "expired":
        path = notify._state(home, notify.LINK_FILE)
        document = json.loads(path.read_text())
        document["expires"] = time.time() - 1
        path.write_text(json.dumps(document))
    if what == "wrong-code":
        state.say("/link 000000" if code != "000000" else "/link 111111", chat=GROUP)
    elif what == "someone-else":
        state.say(f"/link {code}", chat=GROUP, sender=99)
    elif what == "private-chat":
        state.say(f"/link {code}", chat=42)
    else:
        state.say(f"/link {code}", chat=GROUP)
    poll(home)
    assert config(home).group_id == ""
    if what != "wrong-code":
        assert state.sent() == []  # not even a "no"


def test_five_wrong_tries_spend_the_code(home: Path, fake: tuple[FakeTelegram, str]) -> None:
    state, _ = fake
    state.make_group_ready()
    code = notify.start_link(home)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        state.say(f"/link {wrong}", chat=GROUP)
    state.say(f"/link {code}", chat=GROUP)
    poll(home)
    assert config(home).group_id == ""


def test_a_group_without_topics_or_admin_rights_is_told_what_to_change(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    state.make_group_ready()
    state.reply("getChat", 200, {"ok": True, "result": {"is_forum": False}})
    code = notify.start_link(home)
    state.say(f"/link {code}", chat=GROUP)
    poll(home)
    assert config(home).group_id == "" and "Topics" in state.sent()[-1]["text"]
    state.reply("getChat", 200, {"ok": True, "result": {"is_forum": True}})
    state.reply(
        "getChatMember",
        200,
        {"ok": True, "result": {"status": "administrator", "can_manage_topics": False}},
    )
    state.say(f"/link {code}", chat=GROUP)  # the code is still good
    poll(home)
    assert config(home).group_id == "" and "Manage topics" in state.sent()[-1]["text"]
    state.make_group_ready()
    state.say(f"/link {code}", chat=GROUP)
    poll(home)
    assert config(home).group_id == str(GROUP)


# -- sending ------------------------------------------------------------------------------------------------------------


def test_a_ping_goes_to_the_projects_own_topic_made_once(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    cfg = config(home)
    notify.send(cfg, home, "alpha", "first")
    notify.send(cfg, home, "alpha", "second")
    notify.send(cfg, home, "beta", "other project")
    made = state.sent("createForumTopic")
    assert [m["name"] for m in made] == ["alpha", "beta"] and made[0]["chat_id"] == str(GROUP)
    ours = [p for p in state.sent() if p.get("text") in {"first", "second", "other project"}]
    assert {p["chat_id"] for p in ours} == {str(GROUP)}
    threads = [p["message_thread_id"] for p in ours]
    assert threads[0] == threads[1] != threads[2]


def test_without_a_linked_group_everything_goes_to_the_private_chat_as_before(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    notify.send(config(home), home, "alpha", "hello")
    assert state.sent()[-1]["chat_id"] == "42" and "message_thread_id" not in state.sent()[-1]
    assert state.sent("createForumTopic") == []


def test_a_topic_that_was_deleted_is_made_again_and_the_message_still_arrives(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    cfg = config(home)
    notify.send(cfg, home, "alpha", "one")
    state.fail_once["sendMessage"] = (
        400,
        {"ok": False, "error_code": 400, "description": "Bad Request: message thread not found"},
    )
    notify.send(cfg, home, "alpha", "two")
    assert len(state.sent("createForumTopic")) == 2
    assert state.sent()[-1]["text"] == "two"


def test_if_a_topic_cannot_be_made_the_private_chat_is_used_so_nothing_is_lost(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    state.reply(
        "createForumTopic", 400, {"ok": False, "error_code": 400, "description": "no rights"}
    )
    notify.send(config(home), home, "alpha", "still arrives")
    assert state.sent()[-1]["chat_id"] == "42"


# -- receiving ----------------------------------------------------------------------------------------------------------


def make_topic(home: Path, state: FakeTelegram, key: str) -> int:
    notify.send(config(home), home, key, "ping")
    return int(json.loads(notify._state(home, "topics.json").read_text())[key]["thread"])


def test_a_message_in_a_projects_topic_goes_to_that_project_without_an_at_name(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    alpha, beta = make_topic(home, state, "alpha"), make_topic(home, state, "beta")
    state.say("use the new endpoint", chat=GROUP, thread=alpha)
    state.say("different thing", chat=GROUP, thread=beta)
    poll(home)
    assert [i["text"] for i in inbox(home, "alpha")] == ["use the new endpoint"]
    assert [i["text"] for i in inbox(home, "beta")] == ["different thing"]
    reaction = state.sent("setMessageReaction")[0]
    assert reaction["chat_id"] == str(GROUP)  # 👀 lands in the group, not the private chat


def test_the_reaction_when_it_is_handed_over_lands_in_the_group_too(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    alpha = make_topic(home, state, "alpha")
    state.say("hello", chat=GROUP, thread=alpha)
    poll(home)
    items = inbox(home, "alpha")
    assert items and items[0]["chat"] == str(GROUP)


def test_only_the_owner_is_heard_in_the_group(home: Path, fake: tuple[FakeTelegram, str]) -> None:
    state, _ = fake
    linked(home, state)
    alpha = make_topic(home, state, "alpha")
    state.say("do something bad", chat=GROUP, thread=alpha, sender=99)
    state.say("in a topic keel never made", chat=GROUP, thread=9999)
    poll(home)
    assert inbox(home, "alpha") == []


def test_the_private_chat_and_at_names_still_work_after_linking(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    make_topic(home, state, "alpha")
    state.say("@alpha from my phone")
    poll(home)
    assert [i["text"] for i in inbox(home, "alpha")] == ["from my phone"]


def test_stop_in_a_topic_stops_that_project_or_says_nothing_is_working(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    alpha = make_topic(home, state, "alpha")
    state.say("/stop", chat=GROUP, thread=alpha)
    poll(home)
    last = state.sent()[-1]
    assert "Nothing is working in alpha" in last["text"]
    assert (
        last["chat_id"] == str(GROUP) and last["message_thread_id"] == alpha
    )  # answered in the topic
    notify._write(notify.typing_file(home, "alpha"), "1")
    state.say("/stop", chat=GROUP, thread=alpha)
    poll(home)
    assert "stop" in notify.take_control(home, "alpha")


def test_a_command_in_a_topic_is_that_projects_command(
    home: Path, fake: tuple[FakeTelegram, str], tmp_path: Path
) -> None:
    state, _ = fake
    linked(home, state)
    alpha = make_topic(home, state, "alpha")
    state.say("/help", chat=GROUP, thread=alpha)
    poll(home)
    last = state.sent()[-1]
    assert last["chat_id"] == str(GROUP) and last.get("message_thread_id") == alpha


def test_a_tap_on_a_permission_button_in_the_group_counts_only_from_the_owner(
    home: Path, fake: tuple[FakeTelegram, str]
) -> None:
    state, _ = fake
    linked(home, state)
    cfg = config(home)
    api = notify.open_api(cfg, home)
    pending = notify._state(home, "perm", "abcd1234.pending")
    notify._write(pending, "pending\n")
    stranger = {
        "id": "x",
        "data": "perm:abcd1234:allow",
        "from": {"id": 99},
        "message": {"message_id": 1, "chat": {"id": GROUP}},
    }
    owner = {**stranger, "from": {"id": 42}}
    assert notify._tap(cfg, home, api, stranger) is False
    assert notify._tap(cfg, home, api, owner) is True


# -- the commands -------------------------------------------------------------------------------------------------------


def test_the_link_command_waits_for_the_code_and_reports_success(
    home: Path,
    fake: tuple[FakeTelegram, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, _ = fake
    state.make_group_ready()
    monkeypatch.setattr("secrets.randbelow", lambda n: 123456)
    state.say("/link 123456", chat=GROUP)
    assert main(["extensions", "link", "telegram", "--wait-seconds", "20"]) == 0
    out = capsys.readouterr().out
    assert "/link 123456" in out and "keel_test_bot" in out and "linked" in out
    assert config(home).group_id == str(GROUP)


def test_the_link_command_gives_up_when_no_code_arrives(
    home: Path, fake: tuple[FakeTelegram, str], capsys: pytest.CaptureFixture[str]
) -> None:
    state, _ = fake
    state.make_group_ready()
    assert main(["extensions", "link", "telegram", "--wait-seconds", "1"]) == 1
    assert "not linked" in capsys.readouterr().err
    assert config(home).group_id == ""


def test_unlink_goes_back_to_the_private_chat(home: Path, fake: tuple[FakeTelegram, str]) -> None:
    state, _ = fake
    linked(home, state)
    assert main(["extensions", "unlink", "telegram"]) == 0
    assert config(home).group_id == ""
    notify.send(config(home), home, "alpha", "back home")
    assert state.sent()[-1]["chat_id"] == "42"


def test_status_says_which_way_it_is_set(
    home: Path, fake: tuple[FakeTelegram, str], capsys: pytest.CaptureFixture[str]
) -> None:
    state, _ = fake
    main(["extensions", "status"])
    assert "keel extensions link telegram" in capsys.readouterr().out
    linked(home, state)
    main(["extensions", "status"])
    assert "own topic" in capsys.readouterr().out


def test_two_messages_in_two_topics_never_cross(home: Path, fake: tuple[FakeTelegram, str]) -> None:
    """The point of it all: each project's history and replies stay apart, even sent at the same moment."""
    state, _ = fake
    linked(home, state)
    alpha, beta = make_topic(home, state, "alpha"), make_topic(home, state, "beta")
    for i in range(5):
        state.say(f"a{i}", chat=GROUP, thread=alpha)
        state.say(f"b{i}", chat=GROUP, thread=beta)
    poll(home)
    assert [x["text"] for x in inbox(home, "alpha")] == [f"a{i}" for i in range(5)]
    assert [x["text"] for x in inbox(home, "beta")] == [f"b{i}" for i in range(5)]
