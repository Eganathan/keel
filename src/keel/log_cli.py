"""`keel log`: what Keel recorded about itself, newest last. Kept out of `cli.py`, which only registers it."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from keel import logbook
from keel.errors import NotFoundError


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    log = commands.add_parser(
        "log",
        parents=parents,
        help="what Keel recorded about itself: the Telegram hook, failed actions, unexpected errors",
        description="Two small logs, each keeping only its newest lines (about 20 KB): the machine's (the Telegram hook, "
        "in ~/.config/keel/keel.log) and the workspace's (actions, tools, the web page, in .keel/local/keel.log). "
        "They hold facts (what ran, how long, what failed), never message text, tokens or file contents.",
    )
    log.add_argument("--last", type=int, default=40, help="how many lines to show (default 40)")
    log.add_argument(
        "--level",
        choices=["info", "warn", "error"],
        default="info",
        help="show this level and worse",
    )
    log.add_argument("--path", action="store_true", help="say where the log files are")
    log.add_argument("--clear", action="store_true", help="empty the logs")


def _logs(workspace: Path | None) -> list[tuple[str, logbook.Log]]:
    found = [("machine", logbook.user_log())]
    if workspace is not None:
        found.append(("workspace", logbook.workspace_log(workspace)))
    return found


def run(args: argparse.Namespace, workspace: Path | None) -> int:
    logs = _logs(workspace)
    if args.path:
        for name, book in logs:
            print(f"{name}: {book.path}")
        return 0
    if args.clear:
        for _, book in logs:
            book.clear()
        print("logs emptied")
        return 0
    merged = sorted(
        ((entry.at, name, entry) for name, book in logs for entry in book.read(level=args.level)),
        key=lambda row: row[0],
    )[-args.last :]
    if getattr(args, "json", False):
        print(json.dumps([{**_doc(e), "log": name} for _, name, e in merged], indent=2))
        return 0
    if not merged:
        print("the log is empty (nothing has gone wrong or been recorded yet)")
        return 0
    for _, name, entry in merged:
        print(f"{name[:1]} {logbook.line_for(entry)}")
    return 0


def _doc(entry: logbook.Entry) -> dict[str, Any]:
    return {
        "at": entry.at,
        "level": entry.level,
        "where": entry.where,
        "what": entry.what,
        "facts": entry.facts,
    }


def workspace_or_none(finder: Any) -> Path | None:
    try:
        folder: Path = finder()
    except NotFoundError:
        return None
    return folder
