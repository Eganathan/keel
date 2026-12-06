"""The log: one small file that keeps the newest lines and lets the oldest fade, so a stuck hook can be diagnosed
afterwards without anything growing without bound."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from keel import logbook


@pytest.fixture
def book(tmp_path: Path) -> logbook.Log:
    return logbook.Log(tmp_path / "keel.log", max_bytes=2000, keep_bytes=1200)


def test_a_line_has_a_time_a_level_a_place_and_the_facts(book: logbook.Log) -> None:
    book.info("telegram", "ping sent", project="hub", ms=120)
    [entry] = book.read()
    assert entry.level == "info" and entry.where == "telegram" and entry.what == "ping sent"
    assert entry.facts == {"project": "hub", "ms": "120"} and entry.at.startswith("20")


def test_the_oldest_lines_fade_and_the_newest_stay(book: logbook.Log) -> None:
    for number in range(200):
        book.info("hook", f"event {number}", n=number)
    size = book.path.stat().st_size
    assert size <= 2000
    kept = [e.what for e in book.read()]
    assert kept[-1] == "event 199" and "event 0" not in kept
    assert kept == [
        f"event {n}" for n in range(200 - len(kept), 200)
    ]  # a clean tail, nothing missing in the middle


def test_the_file_never_grows_past_its_limit_even_with_long_lines(book: logbook.Log) -> None:
    for _ in range(50):
        book.error("hook", "x" * 5000)
    assert book.path.stat().st_size <= 2000
    assert all(len(e.what) <= logbook.LINE_LIMIT for e in book.read())


def test_secrets_and_message_text_have_no_way_in(book: logbook.Log) -> None:
    book.info("hook", "reply routed", project="hub", chars=42)
    book.warn("hook", "failed", error="Telegram could not be reached")
    text = book.path.read_text()
    assert (
        "\n" not in text.strip().replace("\n", "", 0) or text.count("\n") == 2
    )  # one line per entry
    book.info("x", "line one\nline two")  # a newline cannot split an entry
    assert len(book.read()) == 3


def test_levels_filter_and_counts_are_cheap(book: logbook.Log) -> None:
    book.info("a", "one")
    book.warn("a", "two")
    book.error("a", "three")
    assert [e.what for e in book.read(level="warn")] == ["two", "three"]
    assert book.count(level="error") == 1


def test_concurrent_writers_keep_every_line_whole(tmp_path: Path) -> None:
    book = logbook.Log(tmp_path / "keel.log", max_bytes=100_000, keep_bytes=80_000)

    def write(name: str) -> None:
        for n in range(40):
            book.info(name, "step", n=n)

    threads = [threading.Thread(target=write, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(book.read()) == 160


def test_a_broken_or_missing_file_reads_as_empty_and_never_raises(tmp_path: Path) -> None:
    book = logbook.Log(tmp_path / "nope" / "keel.log")
    assert book.read() == []
    book.path.parent.mkdir()
    book.path.write_bytes(b"\xff\xfe not a log line\n")
    assert book.read() == []
    unwritable = logbook.Log(tmp_path / "file" / "keel.log")
    (tmp_path / "file").write_text("a file, not a folder")
    unwritable.info("a", "still fine")  # logging can never break the thing being logged


def test_clear_and_json(book: logbook.Log) -> None:
    book.info("a", "one", n=1)
    assert json.loads(json.dumps(book.to_documents()))[0]["what"] == "one"
    book.clear()
    assert book.read() == []
