"""`keel extensions` and `keel hook`: set Telegram up once for the machine, and the entry point Claude Code runs.

Kept out of `cli.py`, which only registers it. See `keel.notify` for what the hook does and how messages are addressed."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import getpass
import json
import os
import shutil
import signal
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from keel import logbook, notify, unattended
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
        "--token-env",
        metavar="NAME",
        help="use a token kept in this environment variable (the default is to ask for it, hidden)",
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
    add.add_argument(
        "--permissions",
        action="store_true",
        help="also ask Allow / Deny on Telegram for permission prompts while you are away",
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
    link = sub.add_parser(
        "link",
        parents=parents,
        help="one topic per project: link a Telegram group with Topics turned on, with a one-time code",
        description="Gives each project its own topic in a group, so the history of each stays apart and a reply in a topic "
        "goes to that project without any @name. Make a group, turn Topics on, add your bot as an admin with Manage "
        "topics, then send the code this prints (/link 123456) in the group. Only your own message counts.",
    )
    link.add_argument("name", choices=sorted(BUILT_IN))
    link.add_argument(
        "--wait-seconds", type=int, default=notify.LINK_SECONDS, help=argparse.SUPPRESS
    )
    unlink = sub.add_parser(
        "unlink", parents=parents, help="go back to one private chat (the topics stay in the group)"
    )
    unlink.add_argument("name", choices=sorted(BUILT_IN))
    other = sub.add_parser(
        "disable-others",
        parents=parents,
        help="optional: switch off other tools' Telegram hooks in Claude Code's settings (preview, your yes, a backup)",
    )
    other.add_argument("name", choices=sorted(BUILT_IN))
    sub.add_parser(
        "status", parents=parents, help="what is connected, what it does now, and how to try it"
    )
    change = sub.add_parser(
        "set", parents=parents, help="change how it behaves, without setting it up again"
    )
    change.add_argument("name", choices=sorted(BUILT_IN))
    change.add_argument(
        "--listen-when",
        choices=["away", "always"],
        help="away: wait for your reply only while you are away; always: after every stop",
    )
    change.add_argument(
        "--listen-minutes", type=int, help="how long a stop waits for your reply (0: do not wait)"
    )
    change.add_argument(
        "--detail",
        choices=["status", "full"],
        help="status: only that it finished; full: its last reply too",
    )
    change.add_argument(
        "--permissions",
        choices=["on", "off"],
        help="on: ask Allow / Deny on Telegram for permission prompts while you are away (never allows on its own)",
    )
    change.add_argument(
        "--midturn",
        choices=["on", "off"],
        help="on (default): a message sent while Claude works reaches it between tool calls, and /stop halts it",
    )
    change.add_argument(
        "--progress",
        choices=["on", "off"],
        help="on (default): while you are away, one message shows Claude's progress (time, steps, tool), edited in place and removed at the end",
    )
    change.add_argument(
        "--awake-minutes",
        type=int,
        help="hold the Mac awake this long while a reply is awaited (default 10, 0: never; macOS only)",
    )
    change.add_argument(
        "--away-seconds", type=int, help="no keyboard for this long counts as away (default 90)"
    )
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
    hook.add_argument("agent", choices=["claude", "typing"])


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
    if (
        getattr(_args, "agent", "claude") == "typing"
    ):  # the small background loop that shows "typing"
        key = os.environ.get("KEEL_TYPING_KEY", "")
        if key:
            with contextlib.suppress(Exception):
                notify.typing_loop(home, key)
        return 0
    payload: dict[str, Any] = {}
    previous: dict[
        int, Any
    ] = {}  # put the process's own signal handling back afterwards (tests run this in-process)
    try:
        raw = json.loads(sys.stdin.read() or "{}")
        payload = raw if isinstance(raw, dict) else {}
        config = notify.load_config(home)
        budget = (
            notify.hook_budget_seconds(
                config,
                str(payload.get("hook_event_name")),
                unattended.chosen(home, str(payload.get("session_id") or "")),
            )
            if config
            else 25
        )

        def _alarm(_signum: int, _frame: Any) -> None:
            raise _Budget

        def _stop(_signum: int, _frame: Any) -> None:
            raise KeyboardInterrupt

        with contextlib.suppress(
            ValueError, AttributeError
        ):  # signals only work on the main thread, and not on Windows
            for number, handler in (
                (signal.SIGALRM, _alarm),
                (signal.SIGTERM, _stop),
                (signal.SIGINT, _stop),
            ):
                previous[number] = signal.signal(number, handler)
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
            for which, handler in previous.items():
                signal.signal(which, handler)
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
        always_until=time.time() + notify.ALWAYS_SECONDS if args.listen_when == "always" else 0.0,
        permissions=args.permissions,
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


def allow_permission_buttons(config: notify.Config) -> None:
    """Make sure Claude Code asks Keel about permission prompts, for a session with Unattended mode. The hook says
    nothing for other sessions while permission buttons are off."""
    if _install(replace(config, permissions=True)):
        raise ValidationError(
            f"{notify.claude_settings_path()} could not be changed, so permission prompts would not reach your phone: "
            "fix that file first"
        )


def _install(config: notify.Config) -> int:
    path = notify.claude_settings_path()
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        text = notify.install_hooks(
            existing,
            keel_command(),
            config.listen_minutes,
            permissions=config.permissions,
            midturn=config.midturn,
            python=sys.executable,
        )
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
    print("next: restart Claude Code (or open /hooks), finish any task and your phone gets a ping.")
    print(
        "      see what is active any time: keel extensions status   change behaviour: keel extensions set telegram --help"
    )
    return 0


def _script_name(command: str) -> str:
    """The script a hook command runs, by file name (the word with `telegram` in it), for showing to a person."""
    words = command.split()
    named = next((w for w in words if "telegram" in w.lower()), words[-1] if words else "?")
    return named.rsplit("/", 1)[-1][:60]


def _hook_events(settings_text: str) -> tuple[list[str], list[str]]:
    """(events that carry Keel's hook, other Telegram-looking hook commands from other programs)."""
    try:
        settings = json.loads(settings_text) if settings_text.strip() else {}
    except ValueError:
        return [], []
    ours: list[str] = []
    others: list[str] = []
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    for event, groups in (hooks or {}).items() if isinstance(hooks, dict) else []:
        for group in groups if isinstance(groups, list) else []:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
                if notify._is_ours(command):
                    ours.append(event)
                elif "telegram" in command.lower():
                    others.append(_script_name(command))
    return [e for e in (*notify.HANDLED, *notify.MIDTURN_EVENTS) if e in ours], sorted(set(others))


def _status(home: Path) -> int:
    config = notify.load_config(home)
    if config is None:
        print("telegram: not set up. Run: keel extensions add telegram")
        return 1
    path = notify.claude_settings_path()
    events, others = _hook_events(path.read_text(encoding="utf-8") if path.is_file() else "")
    print(
        f"telegram: connected (chat {config.chat_id}), {'PAUSED' if notify.is_paused(home) else 'on'}"
    )
    if events:
        print(f"Claude Code hooks: {', '.join(events)} ({path})")
        if not set(notify.EVENTS) <= set(events):
            print("  some are missing: run keel extensions add telegram again")
    else:
        print(f"Claude Code hooks: NOT installed in {path}: run keel extensions add telegram")
    if config.group_id:
        print(
            "project topics: each project posts in its own topic of the linked group (keel extensions unlink telegram to stop)"
        )
    else:
        print("one chat for every project (for a topic each: keel extensions link telegram)")
    always_now = notify.effective_listen_when(config) == "always"
    when = (
        "after every stop (testing mode, until "
        + datetime.datetime.fromtimestamp(config.always_until).strftime("%H:%M")
        + ", then back to away)"
        if always_now
        else "only while you are away from the keyboard"
    )
    minutes = (
        f"waits up to {config.listen_minutes} minute{'s' if config.listen_minutes != 1 else ''} for your reply, {when}"
        if config.listen_minutes
        else "does not wait for replies (listen minutes is 0)"
    )
    print(
        f"after Claude stops: sends a ping ({'its last reply' if config.detail == 'full' else 'status only'}), {minutes}"
    )
    idle = notify.idle_seconds()
    if not always_now and config.listen_minutes:
        if idle is None:
            print("  this system cannot tell whether you are at the keyboard, so you count as away")
        elif notify.person_is_here(config):
            print(
                f"  you are at the keyboard now (idle {int(idle)} s), so it would not wait. To try it at your desk:"
            )
            print("    keel extensions set telegram --listen-when always")
        else:
            print(f"  you count as away now (idle {int(idle)} s), so it would wait")
    if config.awake_minutes:
        print(
            f"while it waits for your reply the Mac is held awake up to {config.awake_minutes} min, then it says so and lets it sleep (/keep holds it again)"
            + ("" if sys.platform == "darwin" else " (macOS only: not on this system)")
        )
    if config.permissions:
        installed = "PermissionRequest" in events
        print(
            "permission prompts: Allow / Deny on Telegram while you are away (the terminal asks as usual if nobody answers)"
            + (
                ""
                if installed
                else "; the hook is MISSING: keel extensions set telegram --permissions on"
            )
        )
    else:
        print(
            "permission prompts: stay in the terminal (turn on: keel extensions set telegram --permissions on)"
        )
    midturn_events = {"UserPromptSubmit", "PostToolUse"}
    if config.midturn:
        print(
            "while Claude works: messages you send reach it between tool calls, with 👀 at once; /stop halts it"
            + (
                ""
                if midturn_events <= set(events)
                else "; the hooks are MISSING: keel extensions set telegram --midturn on"
            )
        )
        if config.progress:
            print(
                "  while you are away it also shows one progress message, edited in place and removed at the end"
            )
    else:
        print(
            "while Claude works: messages wait for its next stop (turn on: keel extensions set telegram --midturn on)"
        )
    here = str(Path.cwd().resolve())
    print(f"this project ({Path.cwd().name}): {'muted' if here in config.muted else 'on'}")
    if others:
        print(
            f"note: another tool's Telegram hooks are also installed in Claude Code: {', '.join(others)}"
        )
        print(
            "  Keel only handles what is meant for it (replies to its messages, @project, its own /commands)"
        )
        print(
            "  and leaves everything else in the chat alone, unconfirmed, for whoever it belongs to."
        )
        print(
            "  The two only clash if they read the same bot (Telegram gives each message to one reader)."
        )
        print(
            "  If they share a bot and replies go missing, give Keel its own bot: one minute with @BotFather,"
        )
        print(
            "  then keel extensions add telegram. Keel never changes another tool's hooks unless you ask."
        )
    recent = [e for e in logbook.user_log().read(last=60) if e.where == "telegram"][-4:]
    for entry in recent:
        print(f"  {logbook.line_for(entry)}")
    if not recent:
        print(
            "  nothing recorded yet: finish a task in Claude Code (open /hooks once, or restart it first)"
        )
    print("more detail: keel log")
    return 0


def _disable_others() -> int:
    path = notify.claude_settings_path()
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        settings = json.loads(existing) if existing.strip() else {}
    except ValueError:
        print("Claude Code settings are not valid JSON; fix them by hand first", file=sys.stderr)
        return 1
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    found: list[tuple[str, str]] = []
    if isinstance(hooks, dict):
        for event, groups in hooks.items():
            for group in groups if isinstance(groups, list) else []:
                for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                    command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
                    if "telegram" in command.lower() and not notify._is_ours(command):
                        found.append((event, _script_name(command)))
    if not found:
        print("no other Telegram hooks in Claude Code's settings")
        return 0
    print(f"These hooks (not Keel's) also use Telegram, in {path}:")
    for event, name in found:
        print(f"  {event}: {name}")
    print(
        "Switching them off stops what they do (progress messages, permission buttons, /commands, away detection)."
    )
    print(
        "Keel does pings and replies; the rest is not in Keel yet. A backup is kept, so this can be undone."
    )
    if not sys.stdin.isatty():
        print("a person decides this: run it yourself in a terminal.", file=sys.stderr)
        return 2
    if input("Type yes to switch them off: ").strip().lower() != "yes":
        print("left as they were")
        return 1
    path.with_name(path.name + ".keel-backup").write_text(existing, encoding="utf-8")
    assert isinstance(hooks, dict)
    for event in list(hooks):
        groups = hooks[event]
        kept = []
        for group in groups if isinstance(groups, list) else [groups]:
            inner = [
                h
                for h in (group.get("hooks", []) if isinstance(group, dict) else [])
                if not (
                    isinstance(h, dict)
                    and "telegram" in str(h.get("command", "")).lower()
                    and not notify._is_ours(h.get("command"))
                )
            ]
            if inner:
                kept.append({**group, "hooks": inner})
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"switched off {len(found)}; the previous file is {path.name}.keel-backup (copy it back to undo)"
    )
    return 0


def _link(args: argparse.Namespace, home: Path) -> int:
    config = notify.load_config(home)
    if config is None:
        print("telegram: not set up. Run: keel extensions add telegram", file=sys.stderr)
        return 1
    api = notify.open_api(config, home)
    try:
        bot = "@" + str((api.call("getMe", {}) or {}).get("username", "your bot"))
    except KeelError:
        bot = "your bot"
    code = notify.start_link(home)
    if config.group_id:
        print(
            "a group is linked already: this replaces it, and each project gets a topic in the new one"
        )
    print("To give each project its own topic:")
    print("  1. In Telegram make a group (or pick one) and turn on Topics in its settings.")
    print(f"  2. Add {bot} to it and make it an admin with the Manage topics permission.")
    print("  3. In that group, send this message (only your own message counts):")
    print(f"       /link {code}")
    print(f"The code works once, for {notify.LINK_SECONDS // 60} minutes. Waiting for it...")
    deadline = time.time() + args.wait_seconds
    while time.time() < deadline and notify.link_pending(home):
        notify.poll_once(config, home, timeout=3, api=api)
        if notify.link_pending(home):
            time.sleep(1)
    linked = notify.load_config(home)
    if linked is not None and linked.group_id and not notify.link_exists(home):  # spent: it worked
        print("linked: each project posts in its own topic of that group.")
        return 0
    print(
        "not linked: no matching code arrived in time. Run it again for a new code.",
        file=sys.stderr,
    )
    return 1


def _unlink(home: Path) -> int:
    config = notify.load_config(home)
    if config is None or not config.group_id:
        print("no group is linked")
        return 0
    config.group_id = ""
    notify.save_config(home, config)
    print("unlinked: messages go to your private chat again (the topics stay in the group)")
    return 0


def _set(args: argparse.Namespace, home: Path) -> int:
    config = notify.load_config(home)
    if config is None:
        print("telegram: not set up. Run: keel extensions add telegram", file=sys.stderr)
        return 1
    changes = {
        k: v
        for k, v in {
            "listen_when": args.listen_when,
            "listen_minutes": args.listen_minutes,
            "detail": args.detail,
            "away_seconds": args.away_seconds,
            "permissions": None if args.permissions is None else args.permissions == "on",
            "awake_minutes": args.awake_minutes,
            "midturn": None if args.midturn is None else args.midturn == "on",
            "progress": None if args.progress is None else args.progress == "on",
        }.items()
        if v is not None
    }
    if not changes:
        print(
            "nothing to change: give --listen-when, --listen-minutes, --detail or --away-seconds",
            file=sys.stderr,
        )
        return 1
    for line in apply_changes(home, config, changes):
        print(line)
    return 0


def apply_changes(home: Path, config: notify.Config, changes: dict[str, Any]) -> list[str]:
    """Apply setting changes to the saved Telegram config (and the hook entries they affect). Shared by `keel extensions
    set` and the Extensions page, so the two cannot disagree. Returns the lines to show the person."""
    lines: list[str] = []
    if changes.get("listen_when") == "always":
        config.always_until = time.time() + notify.ALWAYS_SECONDS
        lines.append(
            "always: it waits for your reply after every stop, for the next hour only, then goes back to away."
        )
        lines.append(
            "        (a waiting hook holds the terminal until you press Esc: use it only to test)"
        )
    elif changes.get("listen_when") == "away":
        config.always_until = 0.0
    for key, value in changes.items():
        setattr(
            config,
            key,
            value
            if isinstance(value, bool)
            else max(0, value)
            if isinstance(value, int)
            else value,
        )
    notify.save_config(home, config)
    lines.append("changed: " + ", ".join(f"{k} = {getattr(config, k)}" for k in changes))
    path = notify.claude_settings_path()
    if (
        "listen_minutes" in changes or "permissions" in changes or "midturn" in changes
    ) and path.is_file():
        existing = path.read_text(encoding="utf-8")
        text = notify.install_hooks(
            notify.remove_hooks(existing),
            keel_command(),
            config.listen_minutes,
            permissions=config.permissions or unattended.load(home) is not None,
            midturn=config.midturn,
            python=sys.executable,
        )
        path.with_name(path.name + ".keel-backup").write_text(existing, encoding="utf-8")
        path.write_text(text, encoding="utf-8")
        lines.append("Claude Code's hook timeout updated (open /hooks once, or restart it)")
    return lines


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
        if command == "status":
            return _status(home)
        if command == "link":
            return _link(args, home)
        if command == "unlink":
            return _unlink(home)
        if command == "disable-others":
            return _disable_others()
        if command == "set":
            return _set(args, home)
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
