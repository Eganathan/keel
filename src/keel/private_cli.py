"""`keel private`, `keel save` and `keel sync`: where the workspace lives, and keeping it in step between machines.

Kept out of `cli.py`, which only registers them. Changing where the workspace lives, and sending it anywhere, are for a
person: they need a terminal and a typed yes. Reading the state and `keel save` (a local commit) work anywhere."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from keel import private, sync
from keel.errors import KeelError
from keel.store import Workspace

PERSON = "a person decides this: run it yourself in a terminal ({command})."


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    where = commands.add_parser(
        "private",
        parents=parents,
        help="where the workspace lives: in the project's repository, or in one of its own that the project ignores",
        description="`.keel/` can live in the project's own repository (fine for a private one) or in a repository of "
        "its own that the project ignores (right for a public one). Either is fine; you decide. Keeping it out writes "
        "to the project's .git/info/exclude (local to this clone, never .gitignore), makes .keel/ a repository of its "
        "own and asks for the address of a remote if you have one. It never commits to the project, rewrites history "
        "or deletes a file. A person decides: it needs a terminal.",
    )
    choice = where.add_mutually_exclusive_group()
    choice.add_argument(
        "--keep", action="store_true", help="keep it in the project's repository (and stop asking)"
    )
    choice.add_argument(
        "--clone",
        metavar="ADDRESS",
        help="a new machine: clone the workspace's own repository into .keel and hide it",
    )
    where.add_argument(
        "--remote", metavar="ADDRESS", help="the workspace repository's remote (nothing is sent)"
    )
    where.add_argument(
        "--only-keel",
        action="store_true",
        help="hide only .keel/, not the agent files Keel generated (.mcp.json, skills, commands)",
    )

    save = commands.add_parser(
        "save",
        parents=parents,
        help="commit what changed in a workspace that has a repository of its own (local, sends nothing)",
    )
    save.add_argument(
        "-m", "--message", help="the commit message (default: a short summary of what changed)"
    )

    sync_ = commands.add_parser(
        "sync",
        parents=parents,
        help="save, bring in what the remote has, check it, and send yours (asks first, at a terminal)",
        description="Saves, fetches, shows what would come in, and after your yes merges it, runs the doctor on the "
        "result (going back if it is worse) and pushes. Local state is never sent, symbolic links and a remote that "
        "holds local/ are refused, and actions that arrive wait for your approval. --dry-run only looks.",
    )
    sync_.add_argument(
        "--dry-run", action="store_true", help="fetch and show what would happen; change nothing"
    )
    sync_.add_argument("--no-push", action="store_true", help="bring in, but do not send")


def _terminal(command: str) -> bool:
    if sys.stdin.isatty():
        return True
    print(PERSON.format(command=command), file=sys.stderr)
    return False


def run_private(args: argparse.Namespace, resolve: Callable[[], Workspace]) -> int:
    if args.clone:
        if not _terminal("keel private --clone ADDRESS"):
            return 2
        for line in private.clone(Path.cwd(), args.clone, agent_files=not args.only_keel):
            print(line)
        return 0
    ws = resolve()
    here = private.layout(ws)
    if not here.applies:
        print("nothing to decide: the workspace is not a .keel folder inside a git repository.")
        return 0
    if args.keep:
        if not _terminal("keel private --keep"):
            return 2
        print(private.keep_in_project(ws))
        return 0
    if args.remote is not None or args.only_keel:
        if not _terminal("keel private --remote ADDRESS"):
            return 2
        done = private.keep_out(ws, remote=args.remote, agent_files=not args.only_keel)
        return 0 if done else 1
    _describe(here)
    if here.settled:
        return 0
    if not _terminal("keel private"):
        print("\n".join(private.plan(ws).lines()))
        return 2
    private.ask_home(ws)
    return 0


def _describe(here: private.Layout) -> None:
    if here.own_repo:
        where = "in a repository of its own" + (
            f" (remote: {here.remote})" if here.remote else " (no remote yet)"
        )
        hidden = (
            "the project's repository ignores it"
            if here.hidden
            else "the project's repository does NOT ignore it yet"
        )
        print(f"The workspace is {where}; {hidden}.")
    elif here.choice == private.PROJECT:
        print("The workspace is in the project's repository (you chose that on this machine).")
    else:
        print(
            "The workspace is in the project's repository, and nothing has been decided on this machine yet."
        )
    if here.tracked:
        print(f"The project's repository tracks {len(here.tracked)} file(s) under .keel/.")


def run_save(args: argparse.Namespace, resolve: Callable[[], Workspace]) -> int:
    saved = sync.save(resolve(), args.message)
    print(f"saved {saved.files} file(s): {saved.message}" if saved.committed else "nothing to save")
    return 0


def run_sync(args: argparse.Namespace, resolve: Callable[[], Workspace]) -> int:
    ws = resolve()
    seen = sync.preview(ws)
    print("\n".join(seen.lines()))
    if seen.refused:
        return 1
    if args.dry_run:
        return 0
    if not _terminal("keel sync"):
        return 2
    if input("Type yes to do this: ").strip().lower() != "yes":
        print("nothing was changed")
        return 1
    try:
        for line in sync.run(ws, push=not args.no_push):
            print(line)
    except KeelError as error:
        print(f"keel: {error}", file=sys.stderr)
        return 1
    return 0
