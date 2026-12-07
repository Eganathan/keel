"""`keel permissions`: see the rules Keel's features need, and (at a terminal, with a yes) allow them.

Kept out of `cli.py`, which only registers it."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from keel import permissions
from keel.store import Workspace


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "permissions",
        parents=parents,
        help="the permission rules Keel's features need, and where each stands (add: allow them, at a terminal)",
        description="Claude Code asks before running a tool or command the first time. This lists the exact rules Keel's "
        "features need and writes them to .claude/settings.local.json (not committed) once you say yes at a terminal. "
        "An agent can read the list; it cannot write the rules.",
    )
    sub = parser.add_subparsers(dest="permissions_command")
    sub.add_parser("list", parents=parents, help="the rules and where each stands (the default)")
    add = sub.add_parser(
        "add", parents=parents, help="allow the rules that are not allowed yet (asks you first)"
    )
    add.add_argument("ids", nargs="*", help="only these (default: every one not allowed yet)")
    sub.add_parser("decline", parents=parents, help="say no thanks: setup stops asking")


def run(args: argparse.Namespace, workspace: Workspace) -> int:
    command = args.permissions_command or "list"
    if command == "list":
        have = permissions.allowed_rules(workspace)
        for s in permissions.suggestions(workspace):
            state = "allowed" if set(s.rules) <= have else "not allowed yet"
            print(f"{s.id}: {state}\n  {s.why}")
            for rule in s.rules:
                print(f"    {rule}")
        return 0
    if command == "decline":
        permissions.decline(workspace)
        print("ok: setup will not ask again")
        return 0
    todo = permissions.missing(workspace)
    if args.ids:
        todo = [s for s in todo if s.id in args.ids]
    if not todo:
        print("nothing to add: every rule is already allowed")
        return 0
    print("These rules would be added to .claude/settings.local.json (not committed):")
    for s in todo:
        print(f"  {s.id}: {s.why}")
        for rule in s.rules:
            print(f"    {rule}")
    if not sys.stdin.isatty():
        print(
            "a person decides this: run it yourself in a terminal (keel permissions add).",
            file=sys.stderr,
        )
        return 2
    if input("Type yes to allow them: ").strip().lower() != "yes":
        print("not added")
        return 1
    added = permissions.add(workspace, [s.id for s in todo])
    print(
        f"added {len(added)} rule{'s' if len(added) != 1 else ''}; open /hooks or restart Claude Code to load them"
    )
    return 0
