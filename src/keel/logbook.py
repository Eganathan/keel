"""A small log that keeps the newest lines and lets the oldest fade.

One file, a few kilobytes, one line per event: when it passes `MAX_BYTES` the oldest whole lines are dropped until it is
about `KEEP_BYTES`, so it never grows past a page or two and the end of it is always the latest news. It exists so
that when something sticks (a hook that does not return, a reply that never arrives) there is a record of what each part
did and when. A line carries facts (counts, durations, ids, project names, error text), never message text, tokens or
file contents. Writing is best effort: a log that cannot be written never breaks what it is logging.

Two files are used: `~/.config/keel/keel.log` for the things that run outside a project (the Telegram hook), and
`.keel/local/keel.log` for a workspace (actions, listeners, the web page, the MCP server).
"""

from __future__ import annotations

import contextlib
import datetime
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - no locking on Windows; lines are still appended whole
    fcntl = None  # type: ignore[assignment]

MAX_BYTES = 20_000
KEEP_BYTES = 14_000
LINE_LIMIT = 300
LEVELS = {"info": 0, "warn": 1, "error": 2}
_LINE = re.compile(r"^(\S+) (info|warn|error) (\S+) (.*)$")
_FACT = re.compile(r"(\w+)=(\S+)")


@dataclass
class Entry:
    at: str
    level: str
    where: str
    what: str
    facts: dict[str, str] = field(default_factory=dict)


def _clean(text: object, limit: int = LINE_LIMIT) -> str:
    return " ".join(str(text).split())[:limit]


class Log:
    def __init__(
        self, path: Path, max_bytes: int = MAX_BYTES, keep_bytes: int = KEEP_BYTES
    ) -> None:
        self.path = path
        self.max_bytes = max_bytes
        self.keep_bytes = keep_bytes

    # -- writing -----------------------------------------------------------------------------------------------

    def info(self, where: str, what: str, **facts: object) -> None:
        self._add("info", where, what, facts)

    def warn(self, where: str, what: str, **facts: object) -> None:
        self._add("warn", where, what, facts)

    def error(self, where: str, what: str, **facts: object) -> None:
        self._add("error", where, what, facts)

    def _add(self, level: str, where: str, what: str, facts: dict[str, object]) -> None:
        detail = " ".join(
            f"{k}={_clean(v, 80).replace(' ', '_')}" for k, v in facts.items() if v is not None
        )
        stamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        line = f"{stamp} {level} {_clean(where, 30).replace(' ', '_')} {_clean(what, 120)}"
        line = (line + (" | " + detail if detail else ""))[:LINE_LIMIT] + "\n"
        with contextlib.suppress(OSError, ValueError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._locked():
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
                if self.path.stat().st_size > self.max_bytes:
                    self._trim()

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        if fcntl is None:  # pragma: no cover
            yield
            return
        lock = self.path.with_name(self.path.name + ".lock")
        with lock.open("a+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _trim(self) -> None:
        """Drop the oldest whole lines until about `keep_bytes` is left."""
        lines = self.path.read_bytes().splitlines(keepends=True)
        kept: list[bytes] = []
        size = 0
        for line in reversed(lines):
            if size + len(line) > self.keep_bytes:
                break
            kept.append(line)
            size += len(line)
        temporary = self.path.with_name(f".{self.path.name}.tmp")
        temporary.write_bytes(b"".join(reversed(kept)))
        temporary.replace(self.path)

    # -- reading ------------------------------------------------------------------------------------------------

    def read(self, *, level: str = "info", last: int | None = None) -> list[Entry]:
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        floor = LEVELS.get(level, 0)
        found: list[Entry] = []
        for line in text.splitlines():
            match = _LINE.match(line)
            if not match or LEVELS[match.group(2)] < floor:
                continue
            body, _, detail = match.group(4).partition(" | ")
            found.append(
                Entry(
                    match.group(1),
                    match.group(2),
                    match.group(3),
                    body,
                    dict(_FACT.findall(detail)),
                )
            )
        return found[-last:] if last else found

    def count(self, *, level: str = "error", since_hours: float | None = None) -> int:
        floor = LEVELS[level]
        entries = [e for e in self.read() if LEVELS[e.level] >= floor]
        if since_hours is None:
            return len(entries)
        limit = datetime.datetime.now().astimezone() - datetime.timedelta(hours=since_hours)
        return sum(1 for e in entries if _parse(e.at) >= limit)

    def to_documents(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {"at": e.at, "level": e.level, "where": e.where, "what": e.what, "facts": e.facts}
            for e in self.read(**kwargs)
        ]

    def clear(self) -> None:
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)


def _parse(stamp: str) -> datetime.datetime:
    try:
        return datetime.datetime.fromisoformat(stamp)
    except ValueError:
        return datetime.datetime.min.replace(tzinfo=datetime.UTC)


def user_log() -> Log:
    from keel.notify import user_dir

    return Log(user_dir() / "keel.log")


def workspace_log(root: Path) -> Log:
    return Log(root / "local" / "keel.log")


def line_for(entry: Entry) -> str:
    detail = " ".join(f"{k}={v}" for k, v in entry.facts.items())
    return (
        f"{entry.at[5:19].replace('T', ' ')}  {entry.level:<5} {entry.where:<10} {entry.what}"
        + (f"  [{detail}]" if detail else "")
    )


__all__ = ["Entry", "Log", "line_for", "user_log", "workspace_log"]
