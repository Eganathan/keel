"""`keel hooks`: the table of hooks, a test run, the kill switch, and what Claude Code calls. Kept out of `cli.py`,
which only registers it."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from keel import hookfast, hooks
from keel.errors import ValidationError
from keel.tools import actor_name


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "hooks",
        parents=parents,
        help="what runs on which event: list them, test one, pause them all",
        description="A hook is an approved action with `on:`. It can listen to Keel's events, to Claude Code's "
        "(`claude:<event>`) or to another action finishing (`after_action:<id>`). Add one with `keel actions add` or "
        "`keel actions new --on EVENT`.",
    )
    sub = parser.add_subparsers(dest="hooks_command")
    sub.add_parser("list", parents=parents, help="the hooks and how often each ran (the default)")
    test = sub.add_parser(
        "test", parents=parents, help="what would run for a sample event; nothing is run"
    )
    test.add_argument("event", help="for example before_move or claude:post_tool_use")
    test.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="change the sample, for example tool=Bash or path=src/app.py",
    )
    sub.add_parser("pause", parents=parents, help="stop every hook on this machine until resume")
    sub.add_parser("resume", parents=parents, help="undo pause")
    claude = sub.add_parser(
        "claude",
        parents=parents,
        help="answer a Claude Code event by hand (Claude Code itself calls keel.hookfast)",
    )
    claude.add_argument("event")


def run(args: argparse.Namespace, workspace: Callable[[], Path]) -> int:
    command = args.hooks_command or "list"
    if command == "claude":
        return hookfast.claude(args.event, args.workspace)
    if command == "pause":
        hooks.pause(by=actor_name("cli"), person=sys.stdin.isatty())
        print("every hook is paused on this machine; keel hooks resume starts them again")
        return 0
    if command == "resume":
        print("resumed" if hooks.resume(person=sys.stdin.isatty()) else "nothing was paused")
        return 0
    as_json = bool(getattr(args, "json", False))
    if command == "test":
        return _test(workspace(), args, as_json)
    return _list(workspace(), as_json)


def _list(root: Path, as_json: bool) -> int:
    found = hooks.table(root)
    if as_json:
        print(json.dumps(found, indent=2))
        return 0
    if found["paused"]:
        print("PAUSED on this machine: nothing runs until keel hooks resume")
    if not found["rows"]:
        print("no hooks yet: keel actions add finish-notice, or keel actions new <id> --on EVENT")
        return 0
    line = "{:<26} {:<20} {:<11} {:>6} {:>8} {:>7} {:>7}"
    print(line.format("event", "action", "status", "fired", "blocked", "failed", "avg ms"))
    for r in found["rows"]:
        average = "-" if r["average_ms"] is None else r["average_ms"]
        columns = ("event", "action", "status", "fired", "blocked", "failed")
        print(line.format(*(r[c] for c in columns), average))
    return 0


def _test(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    given: dict[str, str] = {}
    for pair in args.set:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise ValidationError(f"--set must look like NAME=VALUE ({pair!r})")
        given[name] = value
    found = hooks.dry_run(root, args.event, given)
    if as_json:
        print(json.dumps(found, indent=2))
        return 0
    print(f"{found['event']} with a sample: {json.dumps(found['sample'])}")
    if not found["actions"]:
        print("no action listens to it")
    for a in found["actions"]:
        said = "would run" if a["would_run"] else f"would not run ({a['why_not']})"
        print(f"  {a['action']}: {said}" + ("; may block" if a["may_block"] else ""))
    print("nothing was run")
    return 0
