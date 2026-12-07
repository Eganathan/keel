"""`keel registry`: add, list, refresh and remove the lists of tools `find_tool` can also suggest (the Tools site).

Adding and refreshing are the only moments Keel goes online for them, and only because a person typed the command.
Kept out of `cli.py`, which only registers it."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from keel import registries
from keel.errors import KeelError


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "registry",
        parents=parents,
        help="lists of tools published elsewhere (for example https://tools.eknath.dev/index.json) that find_tool can suggest",
        description="A registry is a JSON list of tools. Adding or refreshing one fetches it once, on purpose; find_tool then "
        "searches the copy kept on this machine and never goes online. What a registry says is shown as a suggestion with "
        "its source and is never run by Keel.",
    )
    sub = parser.add_subparsers(dest="registry_command")
    sub.add_parser(
        "list", parents=parents, help="the registries and when each was fetched (the default)"
    )
    add = sub.add_parser("add", parents=parents, help="fetch a registry and remember it")
    add.add_argument("url", help="its address (https, or this machine)")
    sub.add_parser("refresh", parents=parents, help="fetch every registry again")
    rm = sub.add_parser("remove", parents=parents, help="forget a registry")
    rm.add_argument("url")


def run(args: argparse.Namespace) -> int:
    command = args.registry_command or "list"
    try:
        if command == "add":
            record = registries.add(args.url)
            print(f"added {record['name']}: {record['count']} tools remembered")
            return 0
        if command == "refresh":
            for record in registries.refresh():
                print(f"refreshed {record['name']}: {record['count']} tools")
            return 0
        if command == "remove":
            print("removed" if registries.remove(args.url) else "no such registry")
            return 0
    except KeelError as error:
        print(str(error), file=sys.stderr)
        return 1
    rows = registries.listing()
    if getattr(args, "json", False):
        print(json.dumps(rows, indent=2))
    elif not rows:
        print("no registries: keel registry add https://tools.eknath.dev/index.json")
    for row in rows if not getattr(args, "json", False) else []:
        print(f"{row['url']}  ({row['count']} tools, fetched {row['fetched']})")
    return 0
