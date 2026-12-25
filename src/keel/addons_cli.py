"""`keel addons`: see, add, allow, set up and check the programs that connect Keel to other things."""

from __future__ import annotations

import argparse
import os
import sys

from keel import addons, extensions_cli, notify
from keel.errors import KeelError, ValidationError
from keel.projectkey import user_dir

WORDS = {"new": "waits for your yes", "changed": "its files changed: it waits for your yes again",
         "on": "in use", "off": "turned off", "broken": "cannot be used"}  # fmt: skip


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = commands.add_parser(
        "addons",
        help="connect Keel to a git host, a chat or a memory",
        description="With no words: what there is. `on <name>` turns on one that comes with Keel; "
        "`add <folder or https git address>` then `allow <name>` brings in another. See docs/addons.md.",
    )
    parser.add_argument(
        "act", nargs="?", default="list",
        choices=["list", "on", "off", "add", "allow", "set", "check", "remove", "use-chat"],
    )  # fmt: skip
    parser.add_argument("words", nargs="*")


def use_chat(name: str) -> None:
    """Send questions and replies through this add-on (or Telegram again), with the hooks that needs."""
    config = notify.use_chat(user_dir(), name)
    extensions_cli._install(config)


def _list() -> int:
    here = addons.installed()
    for addon in here:
        print(f"{addon.name:12} {WORDS[addons.status(addon)]}: {addon.problem or addon.about}")
        for setting in addon.settings:
            shown, there = addons.value_of(addon, setting)
            print(f"  {setting.name}: {shown if there else 'not set'}")
    others = [name for name in addons.ready() if name not in {a.name for a in here}]
    for name in others:
        print(f"{name:12} comes with Keel: {addons.read(addons.ready()[name]).about}")
    if others:
        print("Turn one on with: keel addons on <name>")
    return 0


def run(args: argparse.Namespace) -> int:
    act, words = args.act, args.words
    needs = {"list": 0, "set": 3}.get(act, 1)
    if act == "set" and len(words) == 2:
        words = [*words, ""]
    if len(words) != needs:
        raise ValidationError(
            "keel addons " + act + {0: "", 3: " <add-on> <NAME> <value>"}.get(needs, " <name>")
        )
    if act == "list":
        return _list()
    if os.environ.get("KEEL_ACTOR"):
        raise KeelError("only the owner changes add-ons")
    name = words[0]
    if act == "add":
        addon = addons.install(name)
        print(f"{addon.name} is in {addon.folder}. Read it, then: keel addons allow {addon.name}")
    elif act == "allow":
        addon = addons.get(name)
        print(
            f"{addon.title}: {addon.about}\nIt runs `{' '.join(addon.run)}` as you, with your files in reach."
        )
        for path in addons.files(addon.folder):
            print(f"  {path}")
        seen = addons.digest(addon.folder)
        if not sys.stdin.isatty() or input("Allow these files? [y/N] ").strip().lower() != "y":
            print("Not allowed.")
            return 1
        addons.allow(name, seen)
    elif act == "on":
        if name in {a.name for a in addons.installed()}:
            addons.switch(name, True)
        else:
            addons.turn_on(name)
        print(f"{name}: {WORDS[addons.status(addons.get(name))]}")
    elif act == "off":
        addons.switch(name, False)
        print(f"{name}: turned off")
    elif act == "set":
        addons.set_value(*words)
        print(f"{name}: {words[1]} is {'set' if words[2] else 'taken away'}")
    elif act == "check":
        print(addons.check(addons.get(name)))
    elif act == "use-chat":
        use_chat("" if name == "telegram" else name)
        print(f"Questions and replies now go through {name}.")
    else:
        addons.remove(name)
        print(f"{name}: removed")
    return 0
