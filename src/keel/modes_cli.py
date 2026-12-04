"""The `keel modes` command: list, new, fork, diff, sync, approve and reject. Kept out of `cli.py`, which only
registers it and says which workspace and project folder to use."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from keel import modes
from keel.errors import ValidationError

SOURCE_LABEL = {"builtin": "built-in", "yours": "yours", "forked": "forked"}


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "modes",
        parents=parents,
        help="ways of working (plan, review, audit ...): list, make your own, fork a built-in, generate commands",
        description="Modes are named ways of working. Built-in ones live in Keel; yours are files in .keel/modes/ "
        "and always win. `keel modes` lists them; `new` and `fork` make a file of yours; `diff` shows what a "
        "built-in changed since you forked it; `sync` previews, and with --write generates the Claude Code "
        "commands and the AGENTS.md section from them. Keel never overwrites a file you wrote and never deletes one.",
    )
    parser.add_argument(
        "--dir", help="the project folder to generate into (default: the workspace's)"
    )
    sub = parser.add_subparsers(dest="modes_command")
    sub.add_parser("list", parents=parents, help="list the modes (the default)")
    for name, text in (
        ("new", "make a mode of your own from a scaffold"),
        ("fork", "copy a built-in into .keel/modes/ to change it"),
        ("diff", "what the built-in changed since you forked it"),
        ("approve", "make a mode an agent proposed active (a person's action)"),
        ("reject", "set aside a mode an agent proposed"),
    ):
        one = sub.add_parser(name, parents=parents, help=text)
        one.add_argument("id", help="the mode id")
    sub.add_parser(
        "none", parents=parents, help="do not generate mode commands here (settles the setup step)"
    )
    sync = sub.add_parser(
        "sync", parents=parents, help="generate the Claude Code commands and the AGENTS.md section"
    )
    sync.add_argument("--write", action="store_true", help="write the files (default: preview)")


def run(args: argparse.Namespace, root: Path, project: Path) -> int:
    command = args.modes_command or "list"
    if command == "list":
        return _list(root, getattr(args, "json", False))
    if command == "new":
        path = modes.new(root, args.id)
        print(
            f"created {path.relative_to(root.parent).as_posix()}; edit it, then: keel modes sync --write"
        )
    elif command == "fork":
        path = modes.fork(root, args.id)
        print(
            f"forked into {path.relative_to(root.parent).as_posix()} (yours now; Keel never rewrites it)"
        )
    elif command == "diff":
        text = modes.diff(root, args.id)
        print(text or f"{args.id}: the same as the built-in")
        if text and modes.get(root, args.id).changed:
            print("the built-in changed since you forked it; keep yours or adopt it in the web UI")
    elif command == "approve":
        path = modes.approve(root, args.id)
        print(f"approved: {path.relative_to(root.parent).as_posix()} is active")
    elif command == "reject":
        modes.reject(root, args.id)
        print(f"set aside the draft {args.id} (kept in .keel/modes/.drafts/.rejected/)")
    elif command == "none":
        marker = modes.modes_dir(root) / modes.NONE_MARKER
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("No generated mode commands in this project.\n", encoding="utf-8")
        print("noted: Keel will not ask about generating mode commands again")
    elif command == "sync":
        return _sync(root, project, write=args.write)
    else:  # pragma: no cover - argparse limits the choices
        raise ValidationError(f"unknown modes command {command!r}")
    return 0


def _list(root: Path, as_json: bool) -> int:
    rows = modes.listing(root)
    drafts = modes.list_drafts(root)
    problems = modes.load_all(root)[1]
    if as_json:
        print(
            json.dumps(
                {
                    "modes": rows,
                    "drafts": [{"id": d.id, "title": d.title, "by": d.proposed_by} for d in drafts],
                },
                indent=2,
            )
        )
        return 0
    for row in rows:
        note = "  (the built-in changed: keel modes diff)" if row["built_in_changed"] else ""
        print(
            f"{row['id']:<10} {SOURCE_LABEL[row['source']]:<9} {row['title']}: {row['description']}{note}"
        )
    for draft in drafts:
        print(
            f"{draft.id:<10} proposal  {draft.title} (by {draft.proposed_by or 'an agent'}; keel modes approve {draft.id})"
        )
    for problem in problems:
        print(f"{problem.id:<10} problem   {problem.message}")
    return 0


def _sync(root: Path, project: Path, *, write: bool) -> int:
    results = modes.apply_outputs(project, root, create=True, dry_run=not write)
    for r in results:
        print(f"{r.action}: {r.output.path.relative_to(project).as_posix()}")
    if not write:
        print("preview only: nothing was written; run `keel modes sync --write` to generate these")
    return 0
