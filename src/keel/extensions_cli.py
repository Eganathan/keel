"""`keel extensions` and `keel hook`: set Telegram up once for the machine, and the entry point Claude Code runs.

Kept out of `cli.py`, which only registers it. See `keel.notify` for what the hook does and how messages are addressed."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any

from keel import notify
from keel.connectors import SendError
from keel.errors import KeelError, ValidationError

PENDING_REF = "file:pending"  # until the token is checked and saved
BUILT_IN = {
    "telegram": "a message when Claude Code stops or needs you, and replies that continue the session"
}


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    ext = commands.add_parser(
        "extensions",
        parents=parents,
        help="things set up once for this machine and used in every project (Telegram)",
        description="Extensions belong to you, not to one project: set one up here and every project (new ones too) "
        "uses it. Today: telegram, which tells you when Claude Code stops or needs you and lets you reply.",
    )
    sub = ext.add_subparsers(dest="extensions_command")
    sub.add_parser("list", parents=parents, help="what is available and installed (the default)")
    add = sub.add_parser("add", parents=parents, help="set an extension up")
    add.add_argument("name", choices=sorted(BUILT_IN))
    where = add.add_mutually_exclusive_group()
    where.add_argument(
        "--token-env", metavar="NAME", help="the environment variable holding the bot token"
    )
    where.add_argument(
        "--token-keychain", metavar="NAME", help="or the keychain entry (service keel) holding it"
    )
    add.add_argument("--wait-seconds", type=int, default=120, help=argparse.SUPPRESS)
    add.add_argument(
        "--chat-id", help="your chat id (found from a message you sent the bot, if left out)"
    )
    add.add_argument(
        "--detail",
        choices=["status", "full"],
        default="status",
        help="status: only that it finished (default); full: its last reply too",
    )
    add.add_argument(
        "--listen-minutes",
        type=int,
        default=30,
        help="how long a stop waits for your reply (0: do not wait)",
    )
    add.add_argument(
        "--listen-when",
        choices=["away", "always"],
        default="away",
        help="away (default): wait for your reply only while nobody is at the keyboard; always: after every stop",
    )
    add.add_argument("--no-hooks", action="store_true", help="do not touch Claude Code's settings")
    add.add_argument("--api-base", help=argparse.SUPPRESS)
    for name, text in (
        ("off", "stop it for this project (--here)"),
        ("on", "start it again for this project (--here)"),
    ):
        one = sub.add_parser(name, parents=parents, help=text)
        one.add_argument("name", choices=sorted(BUILT_IN))
        one.add_argument("--here", action="store_true", required=True, help="this project's folder")
    sub.add_parser(
        "pause", parents=parents, help="stop every extension on this machine until resume"
    )
    sub.add_parser("resume", parents=parents, help="undo pause")
    rm = sub.add_parser(
        "remove",
        parents=parents,
        help="take an extension out of Claude Code's settings and forget its setup",
    )
    rm.add_argument("name", choices=sorted(BUILT_IN))
    test = sub.add_parser("test", parents=parents, help="send a test message")
    test.add_argument("name", choices=sorted(BUILT_IN))

    hook = commands.add_parser(
        "hook", parents=parents, help="what Claude Code runs on its events (not for typing)"
    )
    hook.add_argument("agent", choices=["claude"])


def keel_command() -> str:
    found = shutil.which("keel")
    return found if found else f"{sys.executable} -m keel"


class _Budget(BaseException):
    """Raised by the alarm when a hook run has used its whole budget."""


def run_hook(_args: argparse.Namespace) -> int:
    """Read Claude Code's JSON from stdin, run the event, print its answer. Always succeeds: it must not stop Claude.
    It has a time budget (a hard alarm that ends before Claude Code would kill it) and ends cleanly on Esc (SIGTERM) or
    Ctrl+C, so a wait never outlives the session that started it."""
    home = notify.user_dir()
    payload: dict[str, Any] = {}
    try:
        raw = json.loads(sys.stdin.read() or "{}")
        payload = raw if isinstance(raw, dict) else {}
        config = notify.load_config(home)
        budget = notify.hook_budget_seconds(config) if config else 25

        def _alarm(_signum: int, _frame: Any) -> None:
            raise _Budget

        def _stop(_signum: int, _frame: Any) -> None:
            raise KeyboardInterrupt

        with contextlib.suppress(
            ValueError, AttributeError
        ):  # signals only work on the main thread, and not on Windows
            signal.signal(signal.SIGALRM, _alarm)
            signal.signal(signal.SIGTERM, _stop)
            signal.signal(signal.SIGINT, _stop)
            signal.alarm(budget)
        result = notify.handle(payload)
        if result:
            print(json.dumps(result))
    except _Budget:
        notify.note(
            home,
            "error",
            "hook ran out of time and was stopped",
            event=payload.get("hook_event_name"),
        )
    except KeyboardInterrupt:
        notify.note(
            home,
            "warn",
            "hook interrupted (Esc, or the session ended)",
            event=payload.get("hook_event_name"),
        )
    except Exception as error:  # noqa: BLE001 - nothing may escape into Claude Code
        notify.note(home, "error", "hook failed", error=f"{type(error).__name__}: {error}")
    finally:
        with contextlib.suppress(ValueError, AttributeError):
            signal.alarm(0)
    return 0


def _find_chats(api: notify.Api) -> tuple[list[dict[str, Any]], int]:
    updates = (
        api.call("getUpdates", {"offset": 0, "timeout": 0, "allowed_updates": ["message"]}) or []
    )
    chats: dict[str, dict[str, Any]] = {}
    for update in updates:
        chat = (update.get("message") or {}).get("chat") or {}
        if "id" in chat:
            chats[str(chat["id"])] = chat
    last = max((int(u.get("update_id", 0)) for u in updates), default=0)
    return list(chats.values()), last


def _title(chat: dict[str, Any]) -> str:
    name = " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p)
    return str(chat.get("title") or name or chat.get("username") or chat.get("id"))


def _ask_token(
    base: str | None, home: Path
) -> tuple[notify.Api, notify.Config, dict[str, Any]] | None:
    """Ask for the bot token (nothing is shown as it is typed), check it with Telegram, up to three tries."""
    for attempt in range(3):
        raw = getpass.getpass(
            "Paste your bot's token (from @BotFather: /newbot, or /mybots then API Token). Nothing is shown: "
        )
        token = notify.clean_token(raw)
        if not token:
            continue
        config = notify.Config(token_ref=PENDING_REF, chat_id="", api_base=base)
        api = notify.Api(config, token)
        try:
            return api, config, api.call("getMe", {}) or {}
        except SendError as error:
            left = 2 - attempt
            print(
                f"That token did not work ({error}). Copy the whole token from @BotFather again."
                + (f" {left} tries left." if left else ""),
                file=sys.stderr,
            )
    return None


def _wait_for_chat(
    api: notify.Api, bot: dict[str, Any], seconds: int
) -> tuple[list[dict[str, Any]], int]:
    link = f"https://t.me/{bot['username']}" if bot.get("username") else "your bot in Telegram"
    print(
        f"Now open {link} and send it any message (for example: hi). Waiting up to {seconds} seconds..."
    )
    deadline = time.time() + seconds
    while True:
        chats, last = _find_chats(api)
        if chats or time.time() >= deadline:
            return chats, last
        time.sleep(min(2.0, max(0.1, deadline - time.time())))


def _add(args: argparse.Namespace, home: Path) -> int:
    token_ref: str | None = None
    if args.token_env:
        token_ref = f"env:{args.token_env}"
    elif args.token_keychain:
        token_ref = f"keychain:{args.token_keychain}"
    interactive = token_ref is None
    if interactive and not sys.stdin.isatty():
        print(
            "it needs your bot's token, which only you should type: run it yourself in a terminal "
            "(keel extensions add telegram), or give --token-env NAME / --token-keychain NAME.",
            file=sys.stderr,
        )
        return 1
    config = notify.Config(
        token_ref=token_ref or PENDING_REF,
        chat_id=args.chat_id or "",
        api_base=args.api_base,
        detail=args.detail,
        listen_minutes=max(0, args.listen_minutes),
        listen_when=args.listen_when,
    )
    token = ""
    try:
        if interactive:
            found = _ask_token(args.api_base, home)
            if found is None:
                return 1
            api, _, bot = found
            token = api.token
        else:
            api = notify.open_api(config, home)
            bot = api.call("getMe", {}) or {}
        print(f"bot: @{bot.get('username', '?')} ({bot.get('first_name', '')})".rstrip())
        last = 0
        if not args.chat_id:
            chats, last = (
                _wait_for_chat(api, bot, args.wait_seconds) if interactive else _find_chats(api)
            )
            if not chats:
                print(
                    "Telegram shows no message to the bot yet: send your bot a message (any text), then run this again.",
                    file=sys.stderr,
                )
                return 1
            if len(chats) > 1:
                names = ", ".join(f"{_title(c)} ({c['id']})" for c in chats)
                print(
                    f"several chats wrote to the bot ({names}): run again with --chat-id.",
                    file=sys.stderr,
                )
                return 1
            config.chat_id = str(chats[0]["id"])
            print(f"chat: {_title(chats[0])}")
        notify.send(
            config, home, None, "✅ Keel is connected. You will hear from Claude Code here.", api
        )
        print("test message sent: check your phone")
    except (SendError, KeelError) as error:
        print(f"could not set Telegram up: {error}", file=sys.stderr)
        return 1
    if interactive:
        config.token_ref = notify.save_token(home, token)
    notify.save_config(home, config)
    if last:  # the message used to find the chat is not an instruction
        notify._write(home / notify.STATE / "offset.json", json.dumps({"offset": last + 1}))
    if args.no_hooks:
        print("Claude Code settings left alone (--no-hooks)")
        return 0
    return _install(config)


def _install(config: notify.Config) -> int:
    path = notify.claude_settings_path()
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        text = notify.install_hooks(existing, keel_command(), config.listen_minutes)
    except ValueError as error:
        print(f"Claude Code settings not changed: {error}", file=sys.stderr)
        return 1
    if text != existing:
        if existing:
            backup = path.with_name(path.name + ".keel-backup")
            backup.write_text(existing, encoding="utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(
        f"hooks installed in {path}: Stop, Notification, StopFailure (open /hooks in Claude Code once, or restart it)"
    )
    print("every project now uses it; mute one with: keel extensions off telegram --here")
    return 0


def run(args: argparse.Namespace) -> int:
    home = notify.user_dir()
    command = args.extensions_command or "list"
    try:
        if command == "list":
            config = notify.load_config(home)
            state = "not set up"
            if config is not None:
                state = "installed" + (" (paused)" if notify.is_paused(home) else "")
            print(f"telegram  {state:<20} {BUILT_IN['telegram']}")
            return 0
        if command == "add":
            return _add(args, home)
        if command in {"off", "on"}:
            notify.set_muted(home, str(Path.cwd()), command == "off")
            print(f"telegram is {command} for {Path.cwd().name}")
            return 0
        if command in {"pause", "resume"}:
            notify.set_paused(home, command == "pause")
            print("every extension is paused on this machine" if command == "pause" else "resumed")
            return 0
        if command == "test":
            config = notify.load_config(home)
            if config is None:
                raise ValidationError("Telegram is not set up: run keel extensions add telegram")
            notify.send(config, home, None, "✅ Keel test message.")
            print("sent")
            return 0
        if command == "remove":
            path = notify.claude_settings_path()
            if path.is_file():
                existing = path.read_text(encoding="utf-8")
                path.with_name(path.name + ".keel-backup").write_text(existing, encoding="utf-8")
                path.write_text(notify.remove_hooks(existing), encoding="utf-8")
            (home / notify.CONFIG).unlink(missing_ok=True)
            print(
                "removed from Claude Code's settings; the setup is forgotten (the bot token was never stored here)"
            )
            return 0
    except (KeelError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    raise ValidationError(f"unknown extensions command {command!r}")  # pragma: no cover
