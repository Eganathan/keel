"""The conversation of each crew task, one line per message, in `local/` (never committed): what the owner said,
what an agent wrote and each tool it used, recorded while it works so a page can follow along."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

from keel.errors import ValidationError

SHORT = 240  # of a tool's input
LONG = 20_000  # of one message
_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")  # a task id is used as a file name


CHAT = "~chat"  # the main chat's log: a name no todo can have


def path(root: Path, task: str) -> Path:
    if task != CHAT and not _ID.match(task):
        raise ValidationError(f"{task!r} is not a task id")
    return root / "local" / "crew-log" / f"{task}.jsonl"


def add(root: Path, task: str, who: str, text: str, **also: str) -> None:
    text = text.strip()
    if not text:
        return
    file = path(root, task)
    row = {"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "who": who}
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({**row, "text": text[:LONG], **also}, ensure_ascii=False) + "\n")


def read(root: Path, task: str, since: int = 0) -> list[dict[str, str]]:
    try:
        lines = path(root, task).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines[since:]:
        try:
            rows.append(json.loads(line))
        except ValueError:  # being written right now
            break
    return rows


def _tool(name: str, given: Any) -> str:
    given = given if isinstance(given, dict) else {}
    for key in ("file_path", "command", "pattern", "path", "url", "query", "description"):
        if isinstance(given.get(key), str) and given[key].strip():
            return f"{name} {' '.join(given[key].split())}"[:SHORT]
    return name


def events(line: str) -> tuple[str, list[tuple[str, str]]]:
    """One line of `claude -p --output-format stream-json`: (session id or "", [(kind, text)]). Kind is
    "text" or "tool"."""
    try:
        raw = json.loads(line)
        session = str(raw.get("session_id") or "")
        if raw.get("type") != "assistant":
            return session, []
        found = []
        for part in raw["message"]["content"]:
            if part.get("type") == "text":
                found.append(("text", str(part.get("text", ""))))
            elif part.get("type") == "tool_use":
                found.append(("tool", _tool(str(part.get("name", "tool")), part.get("input"))))
        return session, found
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", []
