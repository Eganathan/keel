"""The crew on the phone: buttons, replies and the session limit. A fake Telegram and a fake agent; the workspace, git
and the guard are real."""

from __future__ import annotations

import datetime
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.helpers import FakeTelegram
from tests.unit.test_crew import Agent, quiet, says, status, ws  # noqa: F401
from tests.unit.test_notify import CHAT, REF, TOKEN, fake  # noqa: F401

from keel import crew, crew_cli, crew_phone, notify
from keel.cli import main
from keel.store import Workspace

DOCUMENT = "# Brief\n\nBuild it blue.\nCREW: DONE a brief"


@pytest.fixture
def phone(
    tmp_path: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    home = tmp_path / "keel-home"
    monkeypatch.setenv("KEEL_HOME", str(home))
    monkeypatch.setenv("KEEL_TEST_TG_TOKEN", TOKEN)
    notify.save_config(home, notify.Config(token_ref=REF, chat_id=CHAT, api_base=fake[1]))
    return home


@pytest.fixture
def starts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    started: list[str] = []

    def start(workspace: Workspace, item: Any) -> dict[str, Any]:
        started.append(item.id)
        return {"started": True, "why": ""}

    monkeypatch.setattr(crew, "start", start)
    return started


def round_of(ws: Workspace, home: Path, answer: str) -> None:  # noqa: F811
    config = notify.load_config(home)
    assert config is not None

    def tell(task: str, text: str) -> None:
        crew_phone.tell(config, home, ws, task, text)

    crew.run_round(ws, crew.Config(), Agent(says(answer)), tell, project="beta")


def read(home: Path) -> None:
    config = notify.load_config(home)
    assert config is not None
    notify.poll_once(config, home)


def buttons(fake_state: FakeTelegram) -> dict[str, str]:
    """The labels and data of the last message that had buttons."""
    for message in reversed(fake_state.sent()):
        rows = message.get("reply_markup", {}).get("inline_keyboard")
        if rows:
            return {b["text"].split(" ", 1)[1]: b["callback_data"] for row in rows for b in row}
    return {}


def toasts(fake_state: FakeTelegram) -> list[str]:
    return [p["text"] for p in fake_state.sent("answerCallbackQuery")]


def plan(ws: Workspace, home: Path) -> None:  # noqa: F811
    crew.remember(ws.root, "three", flow="full")
    round_of(ws, home, DOCUMENT)
    assert status(ws, "three") == "approval"


def test_an_ok_from_the_phone_approves_through_the_real_runner(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    crew.remember(ws.root, "three", flow="full")
    agent = Agent(says(DOCUMENT), says("CREW: DONE built"), says("CREW: DONE checked"))
    waits = []

    def sleep(_seconds: float) -> None:
        waits.append(1)
        assert len(waits) < 4, "the runner never took the reply"
        if len(waits) == 1:
            fake[0].say("OK")

    monkeypatch.setattr(crew, "run_claude", agent)
    monkeypatch.setattr("shutil.which", lambda _name, *_a, **_k: "/usr/bin/claude")
    monkeypatch.setattr(crew_cli, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep))
    assert main(["crew", "run", "--project", "beta", "-w", str(ws.root.parent)]) == 0
    assert status(ws, "three") == "done" and len(agent.calls) == 3


def test_a_ready_document_can_be_read_and_approved_once(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    starts: list[str],
) -> None:
    plan(ws, phone)
    keys = buttons(fake[0])
    assert list(keys) == ["Read it", "Approve", "Send back", "Stop job"]
    assert all(len(data) <= 64 for data in keys.values())
    fake[0].tap(keys["Read it"], message_id=100)
    read(phone)
    assert "Build it blue." in fake[0].sent()[-1]["text"]
    fake[0].tap(keys["Approve"], message_id=100, chat=999)  # not the owner's chat
    read(phone)
    assert status(ws, "three") == "approval" and not starts
    fake[0].tap(keys["Approve"], message_id=100)
    fake[0].tap(keys["Approve"], message_id=100)
    read(phone)
    assert starts == ["three"] and status(ws, "three") == ""
    assert toasts(fake[0])[-2:] == ["Done", crew_phone.GONE]


def test_after_send_back_even_ok_is_a_correction(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    starts: list[str],
) -> None:
    plan(ws, phone)
    fake[0].tap(buttons(fake[0])["Send back"], message_id=100)
    read(phone)
    assert fake[0].sent()[-1]["reply_markup"] == {"force_reply": True}
    fake[0].say("ok")
    read(phone)
    entry = crew.load_state(ws.root)["three"]
    assert entry["status"] == "answered" and entry["reply"] == "comment" and starts == ["three"]


def test_an_old_reply_or_button_never_answers_a_new_question(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    starts: list[str],
) -> None:
    round_of(ws, phone, "CREW: QUESTION which colour? I recommend blue")
    first = buttons(fake[0])
    first_message = notify._read_json(phone / "telegram" / "crew" / "crew-three.json", {})["ids"][0]
    written = time.time() - 60
    fake[0].say("OK", at=written)  # said before this question existed
    read(phone)
    assert status(ws, "three") == "waiting"
    crew.answer(ws, "three", "blue")  # answered on the page instead
    fake[0].tap(first["Use your recommendation"], message_id=first_message)
    read(phone)
    assert toasts(fake[0]) == [crew_phone.GONE]
    round_of(ws, phone, "CREW: QUESTION which size?")
    fake[0].say("blue", reply_to=first_message)
    fake[0].tap(first["Use your recommendation"], message_id=first_message)
    read(phone)
    assert status(ws, "three") == "waiting" and not starts
    assert not notify.take_inbox(phone, "crew-three")
    fake[0].tap(buttons(fake[0])["Use your recommendation"], message_id=100)
    read(phone)
    assert crew.load_state(ws.root)["three"]["answer"] == crew_phone.RECOMMENDED


def test_a_reviewers_limit_offers_another_round_or_as_is(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    starts: list[str],
) -> None:
    crew.remember(
        ws.root,
        "three",
        flow="quick",
        step=1,
        status="approval",
        held_back="the colour",
        question="q",
    )
    config = notify.load_config(phone)
    assert config is not None
    crew_phone.tell(config, phone, ws, "three", "QA still wants changes")
    keys = buttons(fake[0])
    assert list(keys) == ["Another round", "Accept as is", "Stop job"]
    fake[0].tap(keys["Another round"], message_id=100)
    read(phone)
    entry = crew.load_state(ws.root)["three"]
    assert entry["step"] == 0 and entry["back"]["list"] == "the colour" and starts == ["three"]


def test_stop_keeps_a_waiting_job_held_and_a_reply_carries_it_on(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
    starts: list[str],
) -> None:
    round_of(ws, phone, "CREW: QUESTION which colour?")
    fake[0].tap(buttons(fake[0])["Stop job"], message_id=100)
    read(phone)
    assert status(ws, "three") == "waiting" and not starts
    fake[0].say("green")
    read(phone)
    assert crew.load_state(ws.root)["three"]["answer"] == "green" and starts == ["three"]


def test_a_session_limit_is_not_a_failure_and_the_job_carries_on(
    ws: Workspace,  # noqa: F811
    phone: Path,
    fake: tuple[FakeTelegram, str],  # noqa: F811
) -> None:
    limit = "You've hit your session limit · resets 3pm (Asia/Kolkata)"
    round_of(ws, phone, limit)
    entry = crew.load_state(ws.root)["three"]
    assert entry["status"] == "limited" and entry["failures"] == 0 and entry["session"] == "s-1"
    assert entry["resume_at"] > time.time() and list(buttons(fake[0])) == ["Stop job"]
    _, held = crew.pick(ws, 3, "beta")
    assert held == {"three": "limited"}
    crew.remember(ws.root, "three", resume_at=time.time() - 1)
    agent = Agent(says(limit))
    before = len(fake[0].sent())
    assert crew.run_round(ws, crew.Config(), agent, quiet, project="beta") == {"three": "limited"}
    assert agent.calls[0][1][-2:] == ["--resume", "s-1"] and len(fake[0].sent()) == before
    crew.remember(ws.root, "three", resume_at=0)
    done = Agent(says("CREW: DONE it"))
    assert crew.run_round(ws, crew.Config(), done, quiet, project="beta") == {"three": "done"}


NOON = datetime.datetime(2026, 12, 24, 12, 0, tzinfo=datetime.UTC)


@pytest.mark.parametrize(
    ("text", "seconds_on"),
    [
        ("Claude AI usage limit reached|1798131600", 1798131600 - NOON.timestamp() + 60),
        ("Claude AI usage limit reached", 1800),
        ("You've hit your limit · resets 3pm (UTC)", 3 * 3600 + 60),
        ("5-hour limit reached ∙ resets 11:30am (UTC)", 23.5 * 3600 + 60),
        ("You've hit your weekly limit · resets Dec 26, 12pm (UTC)", 48 * 3600 + 60),
        ("You've hit your session limit · resets 3pm (Not/AZone)", 1800),
    ],
)
def test_the_reset_time_is_read_from_the_answer(text: str, seconds_on: float) -> None:
    again = crew.limit_reset(text, NOON)
    assert again is not None and again - NOON.timestamp() == seconds_on


def test_an_answer_that_only_talks_about_limits_is_not_a_limit() -> None:
    assert crew.limit_reset("I handled the case where the usage limit reached its end.") is None
    printed = json.dumps({"result": "The session limit reached code is done", "session_id": "s"})
    assert crew.read_outcome(printed).kind == "failed"
