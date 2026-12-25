"""The `keel actions`, `keel run`, `keel stop` and `keel skills` commands: everything a person needs to use actions
with no agent. Kept out of `cli.py`, which only registers them."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from keel import actions, runs, switches
from keel.errors import ConflictError, ValidationError
from keel.tools import Audit, actor_name

STATUS_TEXT = {
    "approved": "approved",
    "unapproved": "waiting for approval",
    "changed": "CHANGED since approved (off)",
    "off": "switched off",
    "invalid": "invalid",
    "no-script": "script missing",
}


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "actions",
        parents=parents,
        help="extensions: a Markdown file and a script in .keel/actions/ (list, show, approve, run)",
        description="An action is a Markdown file (what it is, and what an agent should do with it) and usually a script. "
        "One an agent drafts is ready at once; one added by hand, or changed since, waits until you approve the exact "
        "files (`keel actions approve`, or the Controls page). Running one needs no agent.",
    )
    sub = parser.add_subparsers(dest="actions_command")
    sub.add_parser(
        "list", parents=parents, help="list the actions and where each stands (the default)"
    )
    for name, text in (
        ("show", "what an action is, and the files an approval would cover"),
        ("approve", "read an action's files and approve them"),
        ("revoke", "withdraw an approval (`off` is the switch that stays)"),
        ("on", "switch an action on"),
        ("off", "switch an action off: it cannot run or listen until switched on"),
        (
            "remove",
            "delete an action's files, approval and count",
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
    added = sub.add_parser(
        "add",
        parents=parents,
        help="copy a starter action into .keel/actions/; it waits until you read and approve it",
    )
    added.add_argument("id", help=f"one of: {', '.join(actions.starters())}")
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
    sub.add_parser("running", parents=parents, help="what is running now, and how runs ended")
    for holder in (sub, commands):  # `keel actions run X` and the shorter `keel run X`
        for name, text in (
            ("run", "run an approved action's script"),
            ("stop", "stop an action that keeps running (every copy, unless --arg picks one)"),
        ):
            one = holder.add_parser(name, parents=parents, help=text)
            one.add_argument("id", help="the action id")
            _arg_option(one)
    logged = sub.add_parser(
        "log", parents=parents, help="the output of an action that keeps running"
    )
    logged.add_argument("id", help="the action id")
    _arg_option(logged)
    skills = commands.add_parser(
        "skills",
        parents=parents,
        help="the project's Claude Code skills: list them, switch one off or on",
    )
    skill_commands = skills.add_subparsers(dest="skills_command")
    skill_commands.add_parser("list", parents=parents, help="list the skills (the default)")
    for name in ("on", "off"):
        one = skill_commands.add_parser(name, parents=parents, help=f"switch a skill {name}")
        one.add_argument("name", help="the skill's folder name in .claude/skills/")


def _arg_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--arg",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="an argument the action declares",
    )


def _person() -> bool:
    """Whether a person is typing: an agent's shell has no terminal. What a person switches off, only a person
    switches back on."""
    return sys.stdin.isatty()


def run(args: argparse.Namespace, root: Path) -> int:
    if args.command == "skills":
        return _skills(root, args)
    top = args.command in ("run", "stop")
    command = args.command if top else args.actions_command or "list"
    as_json = bool(getattr(args, "json", False))
    if command in ("on", "off"):
        actions.switch(root, args.id, command == "on", person=_person(), by=actor_name("cli"))
        _audit(root, "switch_action", "actions", args.id)
        _sync(root)
        print(f"{args.id}: {STATUS_TEXT[actions.get(root, args.id).status]}")
        return 0
    if command == "stop":
        stopped = runs.stop(root, args.id, _given(args) or None)
        if stopped:
            _audit(root, "stop_action", "actions", args.id)
        print(f"stopped {stopped}" if stopped else f"{args.id} is not running")
        return 0 if stopped else 1
    if command == "running":
        return _running(root, as_json)
    if command == "log":
        return _log(root, args)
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
    if command == "add":
        row = actions.add_starter(root, args.id)
        print(
            f"added .keel/actions/{row.id}/, not approved yet: read it with keel actions show {row.id}, "
            f"then keel actions approve {row.id}"
        )
        return 0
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


def _audit(root: Path, tool: str, kind: str, name: str) -> None:
    Audit(root / "local" / "audit.jsonl").record(tool, True, kind, name, actor_name("cli"))


def _running(root: Path, as_json: bool) -> int:
    found = runs.listing(root)
    if as_json:
        print(json.dumps([vars(r) for r in found], indent=2))
        return 0
    if not found:
        print("nothing has been started")
    for r in found:
        given = " ".join(f"{k}={v}" for k, v in r.args.items())
        print(f"{r.action:<20} {r.state:<9} {given:<24} {' '.join(r.urls)}".rstrip())
    return 0


def _log(root: Path, args: argparse.Namespace) -> int:
    given = _given(args)
    copies = [
        r for r in runs.listing(root) if r.action == args.id and (not given or r.args == given)
    ]
    if not copies:
        print(f"{args.id} has not been started", file=sys.stderr)
        return 1
    for r in copies:
        if len(copies) > 1:
            print(f"== {' '.join(f'{k}={v}' for k, v in r.args.items()) or r.action} ({r.state})")
        print(runs.tail(root, r.key).rstrip("\n"))
    return 0


def _skills(root: Path, args: argparse.Namespace) -> int:
    command = args.skills_command or "list"
    if command == "list":
        found = switches.skills(root)
        if not found:
            print("no skills in .claude/skills/")
        for k in found:
            print(f"{k.name:<24} {k.state:<20} {k.description[:70]}".rstrip())
        return 0
    switches.set_skill(root, args.name, command == "on", person=_person(), by=actor_name("cli"))
    _audit(root, "switch_skill", "skills", args.name)
    print(f"{args.name}: {command} (restart a Claude Code session that is already running)")
    return 0


def _sync(root: Path) -> list[str]:
    done = actions.sync_commands(root, actions.project_of(root))
    for line in done:
        print(line)
    return done


def _remove(root: Path, action_id: str) -> int:
    actions.get(root, action_id)  # says so if there is no such action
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
    print(actions.review_text(row.action))
    sha = actions.approve(root, action_id)
    print(f"\napproved {action_id} ({sha[:12]}); it stops again if either file changes")
    if any(e.startswith(actions.CLAUDE) for e in row.action.on):
        print(
            "Claude Code calls Keel for it from .claude/settings.local.json: restart Claude Code or open /hooks once"
        )
    return 0


def _given(args: argparse.Namespace) -> dict[str, str]:
    given: dict[str, str] = {}
    for pair in args.arg:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise ValidationError(f"--arg must look like NAME=VALUE ({pair!r})")
        given[name] = value
    return given


def _run(root: Path, args: argparse.Namespace, as_json: bool) -> int:
    given = _given(args)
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
    elif result.ok and isinstance(result.output, dict) and "state" in result.output:
        print(f"{args.id}: {result.output['state']}")
        for url in result.output["urls"]:
            print(url)
        if result.output["state"] == "running":
            print(f"output: keel actions log {args.id}; stop it: keel stop {args.id}")
        else:
            print(result.output["text"])
    elif result.ok:
        print(
            json.dumps(result.output, indent=2)
            if not isinstance(result.output, dict) or "text" not in result.output
            else result.output["text"]
        )
    else:
        if isinstance(result.output, dict) and result.output.get("text"):
            print(result.output["text"], file=sys.stderr)
        print(f"{args.id} failed: {result.error}", file=sys.stderr)
    for outcome in [] if as_json else result.chained:
        print(f"then {outcome.action}: {outcome.warning or outcome.message or 'ran'}")
    return 0 if result.ok else 1
