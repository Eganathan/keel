"""`keel profile`: say which account and variables a folder's work uses (see `keel.profiles`)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from keel import profiles
from keel.errors import KeelError


def register(commands: Any) -> None:
    top = commands.add_parser(
        "profile",
        help="settings per folder: which Claude account, memory and variables its work uses",
        description="Kept on this machine, never in a workspace. A folder's profile applies to every keel command "
        "for a workspace in it, the web page and the crew included. It does not change your terminal: use "
        "`keel profile run claude` to start another program with the same settings.",
    )
    sub = top.add_subparsers(dest="profile_command", required=True)
    add = sub.add_parser(
        "add", help="add or replace a profile: keel profile add work ~/work --set NAME=value"
    )
    add.add_argument("name")
    add.add_argument("folder")
    add.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", dest="sets")
    add.add_argument("--unset", action="append", default=[], metavar="NAME", dest="unsets")
    sub.add_parser("ls", help="every profile and its folder")
    show = sub.add_parser("show", help="what applies in a folder (default: here)")
    show.add_argument("folder", nargs="?", default=".")
    gone = sub.add_parser("remove", help="forget a profile")
    gone.add_argument("name")
    run = sub.add_parser("run", help="start a program with this folder's settings")
    run.add_argument("program", nargs=argparse.REMAINDER)


def describe(profile: profiles.Profile) -> list[str]:
    return [
        f"  {key} is unset" if value is None else f"  {key}={value}"
        for key, value in profile.env.items()
    ]


def run(args: argparse.Namespace) -> int:
    which = args.profile_command
    if which == "add":
        made = profiles.add(args.name, Path(args.folder), args.sets, args.unsets)
        print("\n".join([f"{made.name}: {made.folder}", *describe(made)]))
    elif which == "ls":
        for profile in profiles.load():
            print(f"{profile.name:<12} {profile.folder}")
        if not profiles.load():
            print("No profiles: every folder uses the terminal's own settings.")
    elif which == "show":
        found = profiles.for_folder(Path(args.folder))
        if found is None:
            print("No profile here: the terminal's own settings are used.")
        else:
            print("\n".join([f"{found.name} ({found.folder})", *describe(found)]))
    elif which == "remove":
        if not profiles.remove(args.name):
            raise KeelError(f"there is no profile called {args.name}")
        print(f"{args.name}: removed.")
    else:
        if not args.program:
            raise KeelError("name the program: keel profile run claude")
        env = profiles.environment(profiles.for_folder(Path.cwd()), os.environ)
        try:
            os.execvpe(args.program[0], args.program, env)  # noqa: S606 - the owner's own command
        except OSError as error:
            raise KeelError(
                f"{args.program[0]} could not be started ({type(error).__name__})"
            ) from None
    return 0
