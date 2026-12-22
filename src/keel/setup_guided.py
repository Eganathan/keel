"""`keel setup --guided`: the questions setup has for a person, asked once, in one sitting, at a terminal.

Telegram first (the git-push permission depends on it), then the permission rules. Each question can be answered
yes, no for now, or never; a person's "never" is remembered and setup stops raising it. Nothing here runs for an
agent: it needs a terminal and a person typing."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from keel import notify, permissions, private
from keel.projectkey import user_dir
from keel.store import Workspace

TELEGRAM_DECLINED = "telegram-declined"


def telegram_declined(home: Path | None = None) -> bool:
    return ((home or user_dir()) / TELEGRAM_DECLINED).is_file()


def decline_telegram(home: Path | None = None) -> None:
    folder = home or user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / TELEGRAM_DECLINED).write_text("no thanks\n", encoding="utf-8")


def telegram_on(home: Path | None = None) -> bool:
    return notify.load_config(home or user_dir()) is not None


def _answer(ask: Callable[[str], str], question: str) -> str:
    reply = ask(f"{question} [y]es / [n]ot now / [never]: ").strip().lower()
    return "never" if reply == "never" else "yes" if reply in ("y", "yes") else "no"


def run(
    workspace: Workspace,
    *,
    ask: Callable[[str], str] = input,
    out: Callable[[str], None] = print,
    interactive: bool | None = None,
    add_telegram: Callable[[], int] | None = None,
) -> int:
    if interactive is None:
        interactive = sys.stdin.isatty()
    if not interactive:
        out("a person answers these: run it yourself in a terminal (keel setup --guided).")
        return 2

    if add_telegram is None:

        def add_telegram() -> int:
            from keel.cli import main

            return main(["extensions", "add", "telegram"])

    out("Keel setup, one sitting. Nothing is changed without a yes.\n")

    if not private.layout(workspace).settled:
        private.ask_home(workspace, ask=ask, out=out)
        out("")

    if telegram_on():
        out(
            "Telegram: already set up for this machine. (A topic for each project: keel extensions link telegram)"
        )
    elif telegram_declined():
        out("Telegram: skipped (you said never). To set it up later: keel extensions add telegram")
    else:
        out(
            "Telegram lets Claude ping your phone when it finishes and take your reply into the session. "
            "One bot for every project on this machine."
        )
        match _answer(ask, "Set up Telegram now?"):
            case "yes":
                if add_telegram() != 0:
                    out("Telegram was not set up. Try again with: keel extensions add telegram")
            case "never":
                decline_telegram()
                out("ok: setup will not ask about Telegram again.")
            case _:
                out("skipped for now.")

    out("")
    if permissions.declined(workspace):
        out("Permissions: skipped (you said never). To look: keel permissions")
    else:
        todo = permissions.missing(workspace)
        if not todo:
            out("Permissions: every rule Keel's features need is allowed.")
        else:
            out(
                "Claude Code asks before these the first time. Allowing them writes only to .claude/settings.local.json (not committed):"
            )
            for s in todo:
                out(f"  {s.id}: {s.why}")
                for rule in s.rules:
                    out(f"    {rule}")
            match _answer(ask, "Allow these exact rules?"):
                case "yes":
                    added = permissions.add(workspace, [s.id for s in todo])
                    out(
                        f"added {len(added)} rule{'s' if len(added) != 1 else ''}; open /hooks or restart Claude Code to load them"
                    )
                case "never":
                    permissions.decline(workspace)
                    out("ok: setup will not ask about permissions again.")
                case _:
                    out("skipped for now.")
    out("\nDone. `keel setup` shows what is left.")
    return 0
