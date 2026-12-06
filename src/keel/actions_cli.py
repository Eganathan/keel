"""The `keel actions` command: list, show, approve, revoke and run. Kept out of `cli.py`, which only registers it."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from keel import actions
from keel.errors import ConflictError, ValidationError

STATUS_TEXT = {
    "approved": "approved",
    "unapproved": "waiting for approval",
    "changed": "CHANGED since approved (off)",
    "invalid": "invalid",
    "no-script": "script missing",
}


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "actions",
        parents=parents,
        help="extensions: a Markdown file and a script in .keel/actions/ (list, show, approve, run)",
        description="An action is a Markdown file (what it is, and what an agent should do with it) and usually a script. "
        "It does nothing until a person approves the exact files; change either file and it stops until approved "
        "again. Approving needs a terminal (or the web page): an agent can write an action but not approve one.",
    )
    sub = parser.add_subparsers(dest="actions_command")
    sub.add_parser(
        "list", parents=parents, help="list the actions and where each stands (the default)"
    )
    for name, text in (
        ("show", "what an action is, and the files an approval would cover"),
        ("approve", "read an action's files and approve them (a person's action, at a terminal)"),
        ("revoke", "switch an approved action off (its slash command goes with it)"),
        (
            "remove",
            "delete an action's files, approval and count (a person's action, at a terminal)",
        ),
    ):
        one = sub.add_parser(name, parents=parents, help=text)
        one.add_argument("id", help="the action id")
    checked = sub.add_parser(
        "check",
        parents=parents,
        help="check an action: its files and script, and its own tests once approved",
    )
    checked.add_argument("id", help="the action id")
    made = sub.add_parser(
        "new", parents=parents, help="start a new action from a small one that already passes check"
    )
    made.add_argument("id", help="the new action's id (lowercase letters, digits, dashes)")
    made.add_argument(
        "--on", action="append", default=[], metavar="EVENT", help="an event it listens to (repeat)"
    )
    sub.add_parser(
        "sync",
        parents=parents,
        help="write a Claude Code slash command for each approved action, and remove the ones no longer approved",
    )
    for holder in (sub, commands):  # `keel actions run X` and the shorter `keel run X`
        run = holder.add_parser("run", parents=parents, help="run an approved action's script")
        run.add_argument("id", help="the action id")
        run.add_argument(
            "--arg",
            action="append",
            default=[],
            metavar="NAME=VALUE",
            help="an argument the action declares",
        )


def run(args: argparse.Namespace, root: Path) -> int:
    command = "run" if args.command == "run" else args.actions_command or "list"
    as_json = bool(getattr(args, "json", False))
    if command == "list":
        return _list(root, as_json)
    if command == "show":
        row = actions.get(root, args.id)
        if row.action is None:
            print(f"{row.id}: invalid: {row.problem}")
            return 1
        print(actions.review_text(row.action))
        print(f"\nstatus: {STATUS_TEXT[row.status]}; runs: {row.runs}")
        return 0
    if command == "approve":
        code = _approve(root, args.id)
        _sync(root)
        return code
    if command == "revoke":
        print("switched off" if actions.revoke(root, args.id) else f"{args.id} was not approved")
        _sync(root)
        return 0
    if command == "remove":
        return _remove(root, args.id)
    if command == "check":
        report = actions.check(root, args.id)
        for line in report.lines:
            print(f"{'ok  ' if line.ok else 'FAIL'} {line.text}")
        return 0 if report.ok else 1
    if command == "new":
        try:
            row = actions.scaffold(root, args.id, tuple(args.on))
        except ConflictError as error:
            print(str(error), file=sys.stderr)
            return 1
        print(
            f"created .keel/actions/{row.id}.md and its script and tests; edit them, then "
            f"keel actions approve {row.id} and keel actions check {row.id}"
        )
        return 0
    if command == "sync":
        _sync(root)
        return 0
    if command == "run":
        return _run(root, args, as_json)
    raise ValidationError(f"unknown actions command {command!r}")  # pragma: no cover


def _sync(root: Path) -> list[str]:
    done = actions.sync_commands(root, actions.project_of(root))
    for line in done:
        print(line)
    return done


def _remove(root: Path, action_id: str) -> int:
    actions.get(root, action_id)  # says so if there is no such action
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(
            f"removing deletes files, so a person does it: run `keel actions remove {action_id}` yourself, "
            "or use the Actions page in keel ui.",
            file=sys.stderr,
        )
        return 2
    answer = input(
        f"This deletes the files of {action_id} for good. Type {action_id} to remove it: "
    )
    if answer.strip() != action_id:
        print("not removed")
        return 1
    print(f"removed: {', '.join(actions.remove(root, action_id))}")
    _sync(root)
    return 0


def _list(root: Path, as_json: bool) -> int:
    rows = actions.listing(root)
    if as_json:
        print(
            json.dumps(
                [
                    {
                        "id": r.id,
                        "status": r.status,
                        "title": r.action.title if r.action else None,
                        "description": r.action.description if r.action else None,
                        "tier": r.action.tier if r.action else None,
                        "runs": r.runs,
                        "last_run": r.last_run,
                        "problem": r.problem,
                    }
                    for r in rows
                ],
                indent=2,
            )
        )
        return 0
    if not rows:
        print(
            "no actions yet: put <id>.md (and its script) in .keel/actions/, then keel actions approve <id>"
        )
        return 0
    for r in rows:
        title = r.action.title if r.action else r.problem
        print(f"{r.id:<20} {STATUS_TEXT[r.status]:<28} runs {r.runs:<4} {title}")
    return 0


def _approve(root: Path, action_id: str) -> int:
    row = actions.get(root, action_id)
    if row.action is None:
        print(f"{action_id} is not a valid action: {row.problem}", file=sys.stderr)
        return 1
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        # A person at a terminal reads the files and answers. An agent's shell has no terminal, so it cannot.
        print(
            "approving needs a terminal, so a person reads it first: run `keel actions approve "
            f"{action_id}` yourself, or approve it in the web page (keel ui).",
            file=sys.stderr,
        )
        return 2
    print(actions.review_text(row.action))
    answer = input(
        f"\nThis runs on your machine with your permissions. Type {action_id} to approve: "
    )
    if answer.strip() != action_id:
        print("not approved")
        return 1
    sha = actions.approve(root, action_id)
    print(f"approved {action_id} ({sha[:12]}); it stops again if either file changes")
    return 0


def _run(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    given: dict[str, str] = {}
    for pair in args.arg:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise ValidationError(f"--arg must look like NAME=VALUE ({pair!r})")
        given[name] = value
    try:
        result = actions.run(root, args.id, given)
    except ConflictError as error:
        print(str(error), file=sys.stderr)
        return 1
    if as_json:
        print(
            json.dumps(
                {
                    "ok": result.ok,
                    "output": result.output,
                    "error": result.error,
                    "ms": result.duration_ms,
                },
                indent=2,
            )
        )
    elif result.ok:
        print(
            json.dumps(result.output, indent=2)
            if not isinstance(result.output, dict) or "text" not in result.output
            else result.output["text"]
        )
    else:
        print(f"{args.id} failed: {result.error}", file=sys.stderr)
    return 0 if result.ok else 1
