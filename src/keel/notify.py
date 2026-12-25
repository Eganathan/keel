"""Telegram for Claude Code, set up once for the machine.

When Claude Code stops, needs you, or fails, a small message goes to your Telegram chat. A reply continues the same
session: the Stop hook waits for it and hands it back to Claude as the next instruction. Everything lives in the user's
own folder (`~/.config/keel/`, or `$KEEL_HOME`), not in a project, so a new project needs no setup, and the hook works in
a folder that has no Keel workspace at all.

Several projects can wait at once, so a message must reach only the one it is meant for:

- a reply to a ping goes to the project that sent that ping;
- `@project text` goes to that project;
- an unaddressed message goes to the one project waiting, or (none waiting) to the last project that pinged, and when
  several wait it asks which, and delivers to none;
- a message for a project with no session waiting is kept in its inbox and handed over at that project's next stop.

Only messages from the configured chat are read; any other chat's are dropped. The token is a reference (`env:NAME` or
`keychain:NAME`), never stored here. The hook never raises: a failure goes to `telegram.log` and Claude carries on.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from keel import logbook, notify_format
from keel.connector_checks import _telegram_problem
from keel.connectors import SendError, _check_url, split_text, tls_context
from keel.errors import KeelError, ValidationError
from keel.projectkey import progress_file, start_companion, stop_companion
from keel.projectkey import (
    project_of as project_of,
)  # re-exported: callers and tests use them from here
from keel.projectkey import slug as slug
from keel.projectkey import typing_file as typing_file
from keel.projectkey import user_dir as user_dir
from keel.secrets import SecretRef, resolve

try:  # one poller at a time; without fcntl (Windows) the sessions simply do not share polling
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

CONFIG = "telegram.json"
NO_TELEGRAM = "env:NO_TELEGRAM"  # an add-on carries the messages and no bot was ever linked
STATE = "telegram"
LOG = "telegram.log"
HOOK_MARK = "hook claude"
EVENTS = ("Stop", "Notification", "StopFailure")
HANDLED = (*EVENTS, "PermissionRequest", "SessionEnd")
PERMISSION_SECONDS = (
    300  # how long a permission prompt waits for a tap before the terminal asks as usual
)
MAX_SENT = 500
SKIP_KEEP_SECONDS = (
    600  # a message that is not Keel's is left unconfirmed this long, for whoever it is for
)
OWN_WINDOW_MINUTES = 30  # an unaddressed message is Keel's only this long after Keel last pinged
TYPING_TICK = 4  # Telegram shows "typing" for about five seconds, so it is renewed this often
TYPING_MAX_SECONDS = 1800
PROGRESS_EVERY = 10.0  # seconds between edits of the progress message
SLEEP_GAP_SECONDS = 45  # a pause this long between two checks means the Mac slept
LID_SECONDS = 5  # how often a wait looks at the lid
MAX_DONE = 200
MAX_PINGS = 100
CLOCK_SLACK = 5  # seconds: Telegram's clock and this machine's may differ a little
MAX_REPLY = 3500
LONG_POLL = (
    5  # seconds one getUpdates may wait: short, so a person coming back is noticed within seconds
)
BACKGROUND_SECONDS = (
    60  # a task output written this recently means background work is still running
)
API_TIMEOUT = 8  # a ping must not hold Claude up
TEMP_ROOTS = [Path(tempfile.gettempdir()), Path("/tmp"), Path("/private/tmp")]


def claude_settings_path() -> Path:
    """The user's own Claude Code settings file (`$KEEL_CLAUDE_SETTINGS` overrides it, for tests)."""
    configured = os.environ.get("KEEL_CLAUDE_SETTINGS")
    return Path(configured) if configured else Path.home() / ".claude" / "settings.json"


# -- configuration -----------------------------------------------------------------------------------------------


@dataclass
class Config:
    token_ref: str
    chat_id: str
    api_base: str | None = None
    detail: str = "status"  # status: only that it finished; full: the last reply too
    listen_minutes: int = 30  # how long a stop waits for a reply (0: do not wait)
    muted: list[str] = field(default_factory=list)  # project folders that stay silent
    listen_when: str = (
        "away"  # away: wait for a reply only while nobody is at the keyboard; always: every stop
    )
    away_seconds: int = 90  # no keyboard or mouse for this long counts as away
    always_until: float = (
        0.0  # "always" is for testing at the desk: it counts only until this time (epoch seconds)
    )
    permissions: bool = False  # ask Allow / Deny on Telegram for permission prompts while away
    midturn: bool = (
        True  # receive messages while Claude is working and hand them over between tool calls
    )
    progress: bool = True  # while you are away, one message shows Claude's progress, edited in place, gone at the end
    awake_minutes: int = (
        10  # hold the Mac awake this long while a reply is awaited (0: never); macOS only
    )
    group_id: str = (
        ""  # a group with Topics turned on: one topic per project instead of one shared chat
    )
    chat_addon: str = ""  # an add-on that carries the messages instead of Telegram


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.chmod(mode)
    temporary.replace(path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


FILE_REF = re.compile(r"^file:[a-z0-9][a-z0-9._-]{0,40}$")
KEY_FILE = "telegram.key"  # the name of the file, not a value


def _check_ref(ref: str) -> None:
    if not FILE_REF.match(ref):
        SecretRef.parse(ref)  # env:NAME or keychain:NAME, or it is refused


def save_token(home: Path, token: str) -> str:
    """Keep the bot token in a file only its owner can read, in the user's own Keel folder (never in a project, never
    committed), and return the reference to it. The same protection as `~/.ssh` and `gh`'s own token file."""
    _write(home / KEY_FILE, clean_token(token) + "\n", mode=0o600)
    return f"file:{KEY_FILE}"


def save_config(home: Path, config: Config) -> None:
    _check_ref(config.token_ref)  # a reference, or it is refused
    if config.detail not in {"status", "full"}:
        raise ValidationError("detail is status or full")
    if config.listen_when not in {"away", "always"}:
        raise ValidationError("listen_when is away or always")
    document = {
        k: v
        for k, v in asdict(config).items()
        if not (v is None or (isinstance(v, list) and not v))
    }  # every value is written, so a later change of a default never changes someone's saved setting
    _write(home / CONFIG, json.dumps(document, indent=2) + "\n")


def load_config(home: Path) -> Config | None:
    document = _read_json(home / CONFIG, None)
    if not isinstance(document, dict) or "token_ref" not in document or "chat_id" not in document:
        return None
    known = {k: v for k, v in document.items() if k in Config.__dataclass_fields__}
    return Config(**known)


def set_muted(home: Path, folder: str, muted: bool) -> None:
    config = load_config(home)
    if config is None:
        raise ValidationError("Telegram is not set up: keel extensions add telegram")
    path = str(Path(folder).resolve())
    others = [m for m in config.muted if m != path]
    config.muted = [*others, path] if muted else others
    save_config(home, config)


def set_paused(home: Path, paused: bool) -> None:
    flag = home / STATE / "paused"
    if paused:
        _write(flag, "paused\n")
    else:
        flag.unlink(missing_ok=True)


def is_paused(home: Path) -> bool:
    return (home / STATE / "paused").exists()


def note(home: Path, level: str, what: str, **facts: object) -> None:
    """One line in the log (see `keel.logbook`): facts only, never message text. Never raises."""
    getattr(logbook.Log(home / "keel.log"), level)("telegram", what, **facts)


def idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input, or None when this system cannot say (then a person is treated
    as away, because waiting is what was asked for)."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(  # noqa: S603, S607 - fixed arguments
            ["ioreg", "-c", "IOHIDSystem"], capture_output=True, timeout=3, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(rb'"HIDIdleTime"\s*=\s*(\d+)', out)
    return int(found.group(1)) / 1e9 if found else None


ALWAYS_SECONDS = 3600  # "always" lasts an hour, then the setting is away again


def effective_listen_when(config: Config) -> str:
    """`away` or `always`. "Always" holds the terminal after every stop, so it only counts until its end time: a
    config that says always with no end time, or one that has passed, means away."""
    if config.listen_when == "always" and time.time() < config.always_until:
        return "always"
    return "away"


def person_is_here(config: Config) -> bool:
    if effective_listen_when(config) == "always":
        return False
    idle = idle_seconds()
    return idle is not None and idle < config.away_seconds


def background_active(payload: dict[str, Any]) -> bool:
    """Whether this session has background agents or commands still running (a task output file written in the last
    minute). A Stop hook that waits holds back their reports, which then only arrive after pressing Esc."""
    session = payload.get("session_id")
    if not isinstance(session, str) or not session:
        return False
    newest = 0.0
    for base in TEMP_ROOTS:
        try:
            for path in base.glob(f"claude-*/*/{session}/tasks/*.output"):
                newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    return newest > 0 and time.time() - newest < BACKGROUND_SECONDS


def _long_wait() -> int:
    from keel import unattended

    return unattended.LONG_WAIT


def hook_budget_seconds(config: Config, event: str = "Stop", chosen: bool = False) -> int:
    """How long one hook run may take in all. Claude Code kills a hook at `listen_minutes * 60 + 60`; this ends first.
    `chosen`: the session has Unattended mode, so its permission prompt waits much longer."""
    if event == "PermissionRequest":
        return (_long_wait() if chosen else PERMISSION_SECONDS) + 20
    return config.listen_minutes * 60 + 30 if config.listen_minutes > 0 else 25


# -- Telegram --------------------------------------------------------------------------------------------------------


class Api:
    """The few Bot API calls the hook needs. A failure is a SendError whose text holds no token."""

    def __init__(self, config: Config, token: str) -> None:
        self.base = (config.api_base or "https://api.telegram.org").rstrip("/")
        self.token = token

    @staticmethod
    def _problem(method: str, code: int) -> str:
        if method == "getUpdates" and code == 409:
            return (
                "another program is reading this bot's messages (another listener, or a webhook is set): "
                "stop it, or give Keel its own bot"
            )
        return _telegram_problem(code)

    def call(self, method: str, payload: dict[str, Any], timeout: float = 15) -> Any:
        url = f"{self.base}/bot{self.token}/{method}"
        _check_url(url)
        request = urllib.request.Request(  # noqa: S310 - the scheme was checked above
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=timeout, context=tls_context()
            ) as response:  # noqa: S310
                document = json.loads(response.read(2_000_000) or b"{}")
        except urllib.error.HTTPError as error:
            said = ""
            with contextlib.suppress(Exception):
                said = str(json.loads(error.read(2000)).get("description", ""))[:80]
            raise SendError(
                self._problem(method, error.code)
                + (
                    f" (Telegram says: {said}, code {error.code})"
                    if said
                    else f" (code {error.code})"
                )
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise SendError("Telegram could not be reached from this machine") from None
        if not document.get("ok"):
            raise SendError(self._problem(method, int(document.get("error_code", 0))))
        return document.get("result")


_TOKEN = re.compile(r"(\d{5,12}):([A-Za-z0-9_-]{20,})")


def clean_token(value: str) -> str:
    """A bot token as BotFather gives it (`123456:ABC...`), found inside whatever was pasted: with spaces, quotes, a
    `NAME=` prefix, a leading `bot`, a whole API address, a terminal's paste markers or invisible characters around it."""
    found = _TOKEN.search(value)
    if found:
        return found.group(0)
    token = "".join(
        ch for ch in value if ch.isprintable() and not ch.isspace()
    )  # nothing recognisable: just tidy it
    token = token.strip("\"'")
    if "=" in token:
        token = token.rsplit("=", 1)[1].strip("\"'")
    if token.lower().startswith("bot") and token[3:4].isdigit():
        token = token[3:]
    return token


def use_chat(home: Path, name: str) -> Config:
    """Let an add-on carry the messages, or Telegram again (""). What was read so far belongs to the other one."""
    from keel import addons

    if name:
        addon = addons.get(name)
        if "chat" not in addon.provides or addons.status(addon) != "on":
            raise ValidationError(f"{name} is not a chat add-on in use")
        # with no Telegram link the owner is known by this name, which only the add-on's `mine` can claim
        config = load_config(home) or Config(token_ref=NO_TELEGRAM, chat_id="owner")
    else:
        found = load_config(home)
        if found is None:
            raise ValidationError("nothing is linked")
        config = found
    config = replace(config, chat_addon=name)
    for name_of in ("offset.json", "done.json", "pinned.json"):
        _state(home, name_of).unlink(missing_ok=True)
    save_config(home, config)
    return config


def open_api(config: Config, home: Path | None = None) -> Api:
    if config.chat_addon:
        from keel import addons

        # it answers the same few calls
        return cast(Api, addons.ChatApi(addons.get(config.chat_addon), config.chat_id))
    if FILE_REF.match(config.token_ref):
        path = (home or user_dir()) / config.token_ref.split(":", 1)[1]
        try:
            return Api(config, clean_token(path.read_text(encoding="utf-8")))
        except OSError:
            raise ValidationError(
                f"the token file {path.name} is missing: run keel extensions add telegram again"
            ) from None
    return Api(config, clean_token(resolve(SecretRef.parse(config.token_ref))))


def branch_of(cwd: str) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603, S607 - fixed arguments
            ["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    name = done.stdout.strip()
    return name if done.returncode == 0 and name and name != "HEAD" else None


# -- state: what was sent, what is waiting, what is queued ---------------------------------------------------------------


def _state(home: Path, *parts: str) -> Path:
    return home.joinpath(STATE, *parts)


def _remember_sent(home: Path, ids: list[int], key: str, cwd: str | None = None) -> None:
    if cwd:
        places = _read_json(_state(home, "projects.json"), {})
        places[key] = cwd
        _write(_state(home, "projects.json"), json.dumps(places))
    sent = _read_json(_state(home, "sent.json"), {})
    for message_id in ids:
        sent[str(message_id)] = key
    sent = dict(list(sent.items())[-MAX_SENT:])
    _write(_state(home, "sent.json"), json.dumps(sent))
    _write(_state(home, "last.json"), json.dumps({"key": key, "at": time.time()}))
    pings = _read_json(_state(home, "pings.json"), {}).get("pings", [])
    _write(
        _state(home, "pings.json"), json.dumps({"pings": [*pings, [time.time(), key]][-MAX_PINGS:]})
    )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError, ValueError):
        return False
    except PermissionError:
        return True
    return True


def register_waiting(home: Path, key: str, minutes: float) -> None:
    until = time.time() + minutes * 60 + 30
    _write(_state(home, "waiting", f"{key}.json"), json.dumps({"pid": os.getpid(), "until": until}))


def unregister_waiting(home: Path, key: str) -> None:
    _state(home, "waiting", f"{key}.json").unlink(missing_ok=True)


def waiting_projects(home: Path) -> list[str]:
    """The projects with a live session waiting for a reply, by name."""
    found = []
    folder = _state(home, "waiting")
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        entry = _read_json(path, {})
        if (
            isinstance(entry, dict)
            and float(entry.get("until", 0)) > time.time()
            and _alive(int(entry.get("pid", 0)))
        ):
            found.append(path.stem)
    return found


def _queue(home: Path, key: str, text: str, message_id: int | None = None) -> None:
    path = _state(home, "inbox", f"{key}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    entry: dict[str, Any] = {"text": text, "id": message_id, "at": time.time()}
    came = REPLY_TO.get()
    if came is not None:
        entry["chat"] = came[
            "chat_id"
        ]  # so the 👌 later lands on the message, wherever it was sent
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def take_inbox_items(home: Path, key: str) -> list[dict[str, Any]]:
    """What was said to a project while no session of it was waiting, once each: `{"text", "id"}` and the chat when it was
    not the private one (the id is the person's own Telegram message, so it can be marked as seen)."""
    path = _state(home, "inbox", f"{key}.jsonl")
    if not path.is_file():
        return []
    taken = path.with_suffix(f".{os.getpid()}.taken")
    try:
        path.replace(
            taken
        )  # whoever renames it first owns it: two sessions cannot both receive a message
    except OSError:
        return []
    items = []
    for line in taken.read_text(encoding="utf-8").splitlines():
        entry = _read_json_text(line)
        if isinstance(entry, dict) and isinstance(entry.get("text"), str):
            item = {"text": entry["text"], "id": entry.get("id")}
            if isinstance(entry.get("chat"), str):
                item["chat"] = entry["chat"]
            items.append(item)
    taken.unlink(missing_ok=True)
    return items


def take_inbox(home: Path, key: str) -> list[str]:
    return [i["text"] for i in take_inbox_items(home, key)]


def post_control(home: Path, key: str, what: str) -> None:
    path = _state(home, "control", f"{key}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"do": what}) + "\n")


def take_control(home: Path, key: str) -> list[str]:
    path = _state(home, "control", f"{key}.jsonl")
    if not path.is_file():
        return []
    taken = path.with_suffix(f".{os.getpid()}.taken")
    try:
        path.replace(taken)
    except OSError:
        return []
    found = [
        str(_read_json_text(line).get("do"))
        for line in taken.read_text().splitlines()
        if isinstance(_read_json_text(line), dict)
    ]
    taken.unlink(missing_ok=True)
    return found


def _read_json_text(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


# -- sending -----------------------------------------------------------------------------------------------------------


# -- where a project's messages go: its own topic in the linked group, or the private chat ----------------------------

REPLY_TO: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "keel_reply_to", default=None
)  # while one incoming message is handled: where it came from, so the answer goes back there


def _topics(home: Path) -> dict[str, Any]:
    found = _read_json(_state(home, "topics.json"), {})
    return found if isinstance(found, dict) else {}


def topic_key(home: Path, thread: int) -> str | None:
    """The project whose topic this is."""
    for key, entry in _topics(home).items():
        if isinstance(entry, dict) and entry.get("thread") == thread:
            return key
    return None


def _forget_topic(home: Path, key: str) -> None:
    topics = _topics(home)
    if topics.pop(key, None) is not None:
        _write(_state(home, "topics.json"), json.dumps(topics))


def _topic_for(config: Config, home: Path, api: Api, key: str) -> int | None:
    entry = _topics(home).get(key)
    if isinstance(entry, dict) and isinstance(entry.get("thread"), int):
        return int(entry["thread"])
    try:
        made = api.call(
            "createForumTopic", {"chat_id": config.group_id, "name": key[:100]}, timeout=API_TIMEOUT
        )
    except KeelError as error:
        note(
            home,
            "warn",
            "could not make a topic, used the private chat",
            project=key,
            error=str(error),
        )
        return None
    thread = made.get("message_thread_id") if isinstance(made, dict) else None
    if not isinstance(thread, int):
        return None
    topics = _topics(home)
    topics[key] = {"thread": thread}
    _write(_state(home, "topics.json"), json.dumps(topics))
    return thread


def destination(config: Config, home: Path, api: Api, key: str | None) -> dict[str, Any]:
    """Where this project's messages go: its topic when a group is linked (made the first time), else the chat."""
    if config.group_id and key and not config.chat_addon:
        thread = _topic_for(config, home, api, key)
        if thread is not None:
            return {"chat_id": config.group_id, "message_thread_id": thread}
    return {"chat_id": config.chat_id}


def _post(
    config: Config,
    home: Path,
    api: Api,
    key: str | None,
    method: str,
    payload: dict[str, Any],
    where: dict[str, Any] | None = None,
) -> Any:
    """Call `method` for a project's place. A topic someone deleted is made again, once."""
    for attempt in (0, 1):
        place = where or destination(config, home, api, key)
        try:
            return api.call(method, {**place, **payload}, timeout=API_TIMEOUT)
        except SendError as error:
            if (
                attempt == 0
                and key
                and "message_thread_id" in place
                and "thread not found" in str(error).lower()
            ):
                _forget_topic(home, key)
                where = None
                continue
            raise


def send(
    config: Config,
    home: Path,
    key: str | None,
    text: str,
    api: Api | None = None,
    cwd: str | None = None,
) -> list[int]:
    """Send `text` to the chat (split if long). Remembers each message id as `key`'s, so a reply to it finds `key`."""
    api = api or open_api(config, home)
    ids: list[int] = []
    where = (
        REPLY_TO.get() if key is None else None
    )  # an answer to a message goes back where it came from
    for piece in split_text(text):
        sent = _post(config, home, api, key, "sendMessage", {"text": piece}, where)
        if isinstance(sent, dict) and "message_id" in sent:
            ids.append(int(sent["message_id"]))
    if key is not None and ids:
        _remember_sent(home, ids, key, cwd)
    return ids


# -- receiving and routing --------------------------------------------------------------------------------------------


def _known_projects(home: Path) -> set[str]:
    """The projects Keel has pinged for, or has a session waiting for."""
    known = set(_read_json(_state(home, "projects.json"), {})) | set(
        _read_json(_state(home, "sent.json"), {}).values()
    )
    return known | set(waiting_projects(home))


def _looking_at(home: Path, written: float) -> str | None:
    """The project that pinged last before a message was written: what the person was looking at when they wrote it.
    Not the project that happens to stop and read the message first."""
    pings = _read_json(_state(home, "pings.json"), {}).get("pings", [])
    before = [(float(t), str(k)) for t, k in pings if float(t) <= written + CLOCK_SLACK]
    if not before:
        return None
    when, key = max(before)
    return key if written - when < OWN_WINDOW_MINUTES * 60 else None


def _target(
    config: Config, home: Path, api: Api, text: str, replied: Any, written: float | None = None
) -> tuple[str | None, str, str]:
    """Which project a message is for, the message without its `@project` prefix, and how that was told: `reply`,
    `named`, `waiting` (one session waits), `last` (the project Keel pinged most recently, within the window) or
    `asked`. A message that is not Keel's at all has no project (None, how empty): it is left alone."""
    sent = _read_json(_state(home, "sent.json"), {})
    if replied is not None and str(replied) in sent:
        return sent[str(replied)], text, "reply"
    named = re.match(r"^@([A-Za-z0-9._-]+)\s+(.*)$", text, re.S)
    if named:
        wanted = slug(named.group(1))
        known = _known_projects(home)
        matches = [wanted] if wanted in known else sorted(k for k in known if k.startswith(wanted))
        if len(matches) == 1:  # the whole name, or a short one that only one project starts with
            return matches[0], named.group(2).strip(), "named"
        if len(matches) > 1:
            names = ", ".join(f"@{m}" for m in matches)
            send(
                config,
                home,
                None,
                f"@{named.group(1)} matches more than one project ({names}). Use the full name.",
                api,
            )
            return None, text, "asked"
        return None, text, ""  # an @name Keel does not know belongs to something else
    waiting = waiting_projects(home)
    if len(waiting) == 1:
        return waiting[0], text, "waiting"
    if len(waiting) > 1:
        names = ", ".join(f"@{w}" for w in waiting)
        send(
            config,
            home,
            None,
            f"Several sessions are waiting ({names}). Start your message with the project, "
            "for example @" + waiting[0] + " and then the instruction, or reply to its message.",
            api,
        )
        return None, text, "asked"
    seen_last = _looking_at(home, written if written is not None else time.time())
    if seen_last is not None:
        return seen_last, text, "last"
    return None, text, ""  # nobody at Keel is expecting it


def _reply(config: Config, home: Path, api: Api, text: str) -> None:
    with contextlib.suppress(KeelError):
        send(config, home, None, text, api)


def _command(
    config: Config, home: Path, api: Api, key: str, text: str, mid: int | None, how: str
) -> None:
    """A `/command`: answered here, or turned into the instruction for the project's Claude session."""
    from keel import notify_commands as commands

    parsed = commands.parse(text)
    if parsed is None:
        _queue(home, key, text, mid)
        return
    name, args = parsed
    if how not in {"reply", "named", "waiting", "topic"}:
        return  # a bare /command with no address may be another tool's: Keel does not guess
    cwd = _read_json(_state(home, "projects.json"), {}).get(key)
    if name == "help":
        _reply(config, home, api, commands.help_text(cwd))
    elif name == "todos":
        _reply(config, home, api, f"{key}: " + commands.todos_text(cwd))
    elif name == "status":
        _reply(
            config,
            home,
            api,
            commands.status_text(key, idle_seconds(), waiting_projects(home), is_paused(home)),
        )
    elif name == "projects":
        working = set(active_projects(home))
        waiting = set(waiting_projects(home))
        lines = [
            f"@{p}"
            + (" · working" if p in working else " · waiting for you" if p in waiting else "")
            for p in sorted(_known_projects(home))
        ]
        _reply(config, home, api, "Projects Keel knows:\n" + "\n".join(lines or ["none yet"]))
    elif name == "keep":
        if key in waiting_projects(home):
            post_control(home, key, "keep")
            _reply(
                config,
                home,
                api,
                f"👍 Listening for another {config.listen_minutes} min for {key}.",
            )
        else:
            _reply(config, home, api, f"Nothing is waiting for {key} right now.")
    else:
        told = commands.instruction(cwd, name, args)
        if told is None:
            known = ", ".join(f"/{n}" for n in sorted(commands.known(cwd)))
            _reply(config, home, api, f"I don't know /{name} in {key}. Known: {known}")
        else:
            _queue(home, key, told, mid)
            _react(config, api, mid, "👀")


def _react(
    config: Config, api: Api, message_id: int | None, emoji: str, chat_id: str | None = None
) -> None:
    """Put a reaction on the person's own message (👀 seen, 👌 handed to Claude). Never raises."""
    if isinstance(message_id, int):
        came = REPLY_TO.get()
        with contextlib.suppress(KeelError):
            api.call(
                "setMessageReaction",
                {
                    "chat_id": chat_id or (came or {}).get("chat_id") or config.chat_id,
                    "message_id": message_id,
                    "reaction": [{"type": "emoji", "emoji": emoji}],
                },
                timeout=API_TIMEOUT,
            )


def _tap(config: Config, home: Path, api: Api, query: dict[str, Any]) -> bool:
    """A button pressed. Only the owner's chat counts, and only for a request still waiting for its answer."""
    message = query.get("message") or {}
    chat = str((message.get("chat") or {}).get("id"))
    mine = chat == config.chat_id or (
        bool(config.group_id)
        and chat == config.group_id
        and str((query.get("from") or {}).get("id")) == config.chat_id
    )
    if not mine:
        return False
    parts = str(query.get("data", "")).split(":")
    if parts[0] in {"crew", "mode"}:
        from keel import crew_phone, unattended

        where: dict[str, Any] = {"chat_id": chat}
        if isinstance(message.get("message_thread_id"), int):
            where["message_thread_id"] = message["message_thread_id"]
        came = REPLY_TO.set(where)
        try:
            handler = crew_phone.tap if parts[0] == "crew" else unattended.tap
            return handler(config, home, api, query)
        finally:
            REPLY_TO.reset(came)
    if (
        len(parts) != 3
        or parts[0] != "perm"
        or parts[2] not in {"allow", "deny"}
        or not re.fullmatch(r"[0-9a-f]{8}", parts[1])
    ):
        return False  # some other tool's button
    pending = _state(home, "perm", f"{parts[1]}.pending")
    settled = not pending.is_file()
    if not settled:
        _write(_state(home, "perm", f"{parts[1]}.decision"), json.dumps({"decision": parts[2]}))
    said = (
        "That request is already settled"
        if settled
        else ("Allowed" if parts[2] == "allow" else "Denied")
    )
    with contextlib.suppress(KeelError):
        api.call(
            "answerCallbackQuery",
            {"callback_query_id": query.get("id"), "text": said},
            timeout=API_TIMEOUT,
        )
    return True


def active_projects(home: Path) -> list[str]:
    """The projects with a poller running: the ones whose Claude is working right now."""
    folder = _state(home, "typing")
    return sorted(p.stem for p in folder.glob("*.pid")) if folder.is_dir() else []


def _stop_command(
    config: Config, home: Path, api: Api, mid: int | None, only: str | None = None
) -> bool:
    """/stop halts the one project that is working. Keel answers only when something of its own is working: with
    nothing running, the word may be meant for another tool, so it is left alone. Sent in a project's own topic it
    is plainly Keel's: it stops that project, or says nothing is working there."""
    working = active_projects(home)
    if only is not None:
        if only not in working:
            _reply(config, home, api, f"Nothing is working in {only} right now.")
            return True
        working = [only]
    if not working:
        return False
    if len(working) > 1:
        names = ", ".join(f"@{w}" for w in working)
        _reply(
            config,
            home,
            api,
            f"Several are working ({names}). Reply with /stop to the one to stop.",
        )
        return True
    post_control(home, working[0], "stop")
    _react(config, api, mid, "👀")
    _reply(config, home, api, f"🛑 Stopping {working[0]} at its next step.")
    return True


def _from_us(config: Config, message: dict[str, Any]) -> dict[str, Any] | None:
    """Where a message came from, if it is the owner's: their private chat with the bot, or their own message in the
    linked group (never anyone else's, whatever they send there)."""
    chat_id = str((message.get("chat") or {}).get("id"))
    if chat_id == config.chat_id:
        return {"chat_id": chat_id}
    if (
        config.group_id
        and chat_id == config.group_id
        and str((message.get("from") or {}).get("id")) == config.chat_id
    ):
        where: dict[str, Any] = {"chat_id": chat_id}
        if isinstance(message.get("message_thread_id"), int):
            where["message_thread_id"] = message["message_thread_id"]
        return where
    return None


def _route(config: Config, home: Path, api: Api, update: dict[str, Any]) -> bool:
    """Handle an update if it is Keel's and say so. A message that is not Keel's (another chat, another tool's
    command, nobody expecting it) is left alone and returns False, so it is not confirmed away from its owner."""
    if isinstance(update.get("callback_query"), dict):
        return _tap(config, home, api, update["callback_query"])
    message = update.get("message")
    if not isinstance(message, dict):
        return False
    if _link_attempt(config, home, api, message):
        return True
    where = _from_us(config, message)
    if where is None:
        return False
    token = REPLY_TO.set(where)  # whatever is answered goes back to where this came from
    try:
        return _route_message(config, home, api, message, where)
    finally:
        REPLY_TO.reset(token)


def _route_message(
    config: Config, home: Path, api: Api, message: dict[str, Any], where: dict[str, Any]
) -> bool:
    text = str(message.get("text") or "").strip()
    mid = message.get("message_id") if isinstance(message.get("message_id"), int) else None
    if not text:
        return False
    thread = where.get("message_thread_id")
    topic = topic_key(home, thread) if isinstance(thread, int) else None
    if isinstance(thread, int) and topic is None:
        return False  # a topic Keel did not make: not its to answer
    if re.fullmatch(r"/stop(@\w+)?", text.strip(), re.I):
        return _stop_command(config, home, api, mid, topic)
    if (
        re.fullmatch(r"/status(@\w+)?", text, re.I)
        and thread is None
        and not message.get("reply_to_message")
    ):
        from keel import crew_phone, unattended

        if unattended.is_on(home):  # else the word may be meant for another tool
            crew_phone.status(config, home, api)
            return True
    if topic is not None:  # the topic says which project: no guessing
        if text.startswith("/"):
            _command(config, home, api, topic, text, mid, "topic")
        else:
            _deliver(config, home, api, topic, text, message, thread)
        return True
    written = message.get("date")
    key, text, how = _target(
        config,
        home,
        api,
        text,
        (message.get("reply_to_message") or {}).get("message_id"),
        float(written) if isinstance(written, int | float) else None,
    )
    if how == "asked":
        return True
    if key is None:
        return False
    if text.startswith("/"):
        if how not in {"reply", "named", "waiting"}:
            return False
        _command(config, home, api, key, text, mid, how)
        return True
    _deliver(config, home, api, key, text, message, thread)
    return True


def _deliver(
    config: Config,
    home: Path,
    api: Api,
    key: str,
    text: str,
    message: dict[str, Any],
    thread: int | None,
) -> None:
    """Words for a crew job act at once; words for a Claude Code session wait in its inbox."""
    mid = message.get("message_id") if isinstance(message.get("message_id"), int) else None
    if key.startswith("crew-"):
        from keel import crew_phone

        replied = (message.get("reply_to_message") or {}).get("message_id")
        written = message.get("date")
        if crew_phone.said(
            config,
            home,
            api,
            key,
            text,
            mid,
            None if replied == thread else replied,  # in a topic, "reply" to its first message
            float(written) if isinstance(written, int | float) else None,
        ):
            return
    _queue(home, key, text, mid)
    _react(config, api, mid, "👀")


# -- linking a group: one topic per project --------------------------------------------------------------------------

LINK_FILE = "link.json"
LINK_SECONDS = 600
LINK_TRIES = 5


def start_link(home: Path) -> str:
    """Make a one-time code, good for ten minutes and five tries. Only its hash is kept."""
    code = f"{secrets.randbelow(10**6):06d}"
    _write(
        _state(home, LINK_FILE),
        json.dumps(
            {
                "hash": hashlib.sha256(code.encode()).hexdigest(),
                "expires": time.time() + LINK_SECONDS,
                "tries": 0,
            }
        ),
    )
    return code


def link_exists(home: Path) -> bool:
    """A code is on file (it is removed the moment it is used)."""
    return _state(home, LINK_FILE).is_file()


def link_pending(home: Path) -> bool:
    pending = _read_json(_state(home, LINK_FILE), {})
    return bool(pending) and float(pending.get("expires", 0)) >= time.time()


def _group_problem(api: Api, group: str) -> str | None:
    """Why this group cannot hold project topics yet, in words for the person; None when it can."""
    try:
        info = api.call("getChat", {"chat_id": group}, timeout=API_TIMEOUT)
    except KeelError:
        return "I cannot read this group. Make me an admin, then send the code again."
    if not isinstance(info, dict) or not info.get("is_forum"):
        return "Turn on Topics in this group's settings, then send the code again."
    try:
        me = api.call("getMe", {}, timeout=API_TIMEOUT)
        member = api.call(
            "getChatMember",
            {"chat_id": group, "user_id": (me or {}).get("id")},
            timeout=API_TIMEOUT,
        )
    except KeelError:
        member = None
    status = (member or {}).get("status") if isinstance(member, dict) else None
    if status == "creator" or (
        status == "administrator" and member and member.get("can_manage_topics")
    ):
        return None
    return "Make me an admin with the Manage topics permission, then send the code again."


def _link_attempt(config: Config, home: Path, api: Api, message: dict[str, Any]) -> bool:
    """`/link 123456` sent in a group by the owner while a code is waiting. Anyone else, any other text, a spent or
    expired code: nothing happens and nothing is said, so the group learns nothing."""
    chat = message.get("chat") or {}
    found = re.fullmatch(r"/link(?:@\w+)?\s+(\d{6})", str(message.get("text") or "").strip())
    if (
        not found
        or chat.get("type") not in {"group", "supergroup"}
        or str((message.get("from") or {}).get("id")) != config.chat_id
    ):
        return False
    pending = _read_json(_state(home, LINK_FILE), {})
    if (
        not pending
        or float(pending.get("expires", 0)) < time.time()
        or int(pending.get("tries", 0)) >= LINK_TRIES
    ):
        return False
    group = str(chat.get("id"))
    place: dict[str, Any] = {"chat_id": group}
    if isinstance(message.get("message_thread_id"), int):
        place["message_thread_id"] = message["message_thread_id"]

    def say(text: str) -> None:
        with contextlib.suppress(KeelError):
            api.call("sendMessage", {**place, "text": text}, timeout=API_TIMEOUT)

    given = hashlib.sha256(found.group(1).encode()).hexdigest()
    if not hmac.compare_digest(given, str(pending.get("hash", ""))):
        pending["tries"] = int(pending.get("tries", 0)) + 1
        _write(_state(home, LINK_FILE), json.dumps(pending))
        say(
            "That code did not match."
            + (" Ask for a new one." if pending["tries"] >= LINK_TRIES else "")
        )
        return True
    problem = _group_problem(api, group)
    if problem:
        say(problem)  # the code stays good: fix it and send it again
        return True
    fresh = load_config(home) or config
    if fresh.group_id and fresh.group_id != group:
        _write(_state(home, "topics.json"), "{}")  # topics belong to one group
    fresh.group_id = config.group_id = group
    save_config(home, fresh)
    _state(home, LINK_FILE).unlink(missing_ok=True)
    note(home, "info", "group linked for project topics")
    say(
        "✅ Linked. Each project gets its own topic here the first time it has something to say. "
        "Your private chat with me still works."
    )
    return True


@contextlib.contextmanager
def _poll_lock(home: Path) -> Iterator[bool]:
    """True for the one process that may poll Telegram now (two pollers would steal each other's updates)."""
    if fcntl is None:  # pragma: no cover
        yield True
        return
    path = _state(home, "poll.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def poll_once(config: Config, home: Path, timeout: int = 0, api: Api | None = None) -> bool:
    """Read new messages and file each of Keel's in the right project's inbox. A message that is not Keel's is left
    unconfirmed (Telegram keeps it for whoever it is for) for `SKIP_KEEP_SECONDS`, then let go, so a bot shared with
    another tool is not emptied by Keel. Returns False when another process is polling."""
    with _poll_lock(home) as mine:
        if not mine:
            return False
        api = api or open_api(config, home)
        offset = int(_read_json(_state(home, "offset.json"), {}).get("offset", 0))
        updates = (
            api.call(
                "getUpdates",
                {
                    "offset": offset,
                    "timeout": timeout,
                    "allowed_updates": ["message", "callback_query"],
                },
                timeout=timeout + 10,
            )
            or []
        )
        done = [int(i) for i in _read_json(_state(home, "done.json"), {}).get("ids", [])]
        first_seen: dict[str, float] = _read_json(_state(home, "pinned.json"), {})
        pin: int | None = (
            None  # the first update left unconfirmed: nothing after it is confirmed either
        )
        top = offset
        now = time.time()
        for update in updates:
            uid = int(update.get("update_id", 0))
            top = max(top, uid + 1)
            if uid in done:
                continue
            if _route(config, home, api, update):
                done.append(uid)
                first_seen.pop(str(uid), None)
            elif now - float(first_seen.setdefault(str(uid), now)) >= SKIP_KEEP_SECONDS:
                first_seen.pop(str(uid), None)  # nobody took it in time: let it go
            elif pin is None:
                pin = uid
        offset = top if pin is None else pin
        _write(_state(home, "done.json"), json.dumps({"ids": done[-MAX_DONE:]}))
        _write(_state(home, "pinned.json"), json.dumps(first_seen))
        _write(_state(home, "offset.json"), json.dumps({"offset": offset}))
        return True


class _Awake:
    """The `caffeinate` process that keeps the Mac from idle-sleeping, for a bounded time."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process

    def release(self) -> None:
        with contextlib.suppress(OSError):
            self.process.terminate()


def awake_seconds(config: Config) -> float:
    return max(0, config.awake_minutes) * 60.0


def hold_awake(seconds: float) -> _Awake | None:
    """Keep the Mac awake for `seconds` (never longer: `caffeinate -t` ends by itself, and Keel releases it earlier).
    macOS only; returns None where there is nothing to hold with. It reads no input and changes no setting."""
    if sys.platform != "darwin" or not shutil.which("caffeinate") or seconds <= 0:
        return None
    try:
        return _Awake(
            subprocess.Popen(  # noqa: S603, S607 - fixed arguments
                ["caffeinate", "-i", "-t", str(int(seconds))],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
    except OSError:
        return None


def _here(config: Config, home: Path, session: str) -> bool:
    """Whether the person is at this computer. A session with Unattended mode behind a closed lid is never theirs."""
    from keel import unattended

    if unattended.chosen(home, session) and unattended.lid_closed():
        return False
    return person_is_here(config)


class _Lid:
    """Says when the lid closes or opens during a wait, so a silent bot is explained. It only reads. Off with the
    keep-awake setting; quiet while Unattended mode is on, which reports the lid itself."""

    def __init__(self) -> None:
        self.closed: bool | None = None
        self.looked = 0.0

    def look(self, config: Config, home: Path, key: str, api: Api) -> None:
        from keel import unattended

        if config.awake_minutes <= 0 or time.time() - self.looked < LID_SECONDS:
            return
        self.looked = time.time()
        before, self.closed = self.closed, unattended.lid_closed()
        if before is None or self.closed is None or before == self.closed:
            return
        if unattended.is_on(home):
            return
        said = (
            f"💻 Lid closed: this computer may sleep, and hears nothing until it is opened ({key})."
            if self.closed
            else f"💻 Lid opened; listening ({key})."
        )
        with contextlib.suppress(KeelError):
            send(config, home, None, said, api)


def wait_for_reply(
    config: Config,
    home: Path,
    key: str,
    minutes: float,
    tick: float = 1.0,
    api: Api | None = None,
    here: Callable[[Config], bool] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Wait up to `minutes` for something said to project `key`. Returns the texts and why it stopped: `reply`,
    `timeout`, or `back` (a person returned to the keyboard, so the session is theirs again). Registers as waiting so an
    unaddressed message can find this session, and always unregisters, even when interrupted. While waiting the Mac is
    held awake for a bounded time (a sleeping Mac hears nothing), and a long gap between checks is reported as sleep."""
    api = api or open_api(config, home)
    deadline = time.time() + minutes * 60
    awake: _Awake | None = None
    try:  # from the moment it shows as waiting: Esc can arrive while the Mac is still being held awake
        register_waiting(home, key, minutes)
        awake = hold_awake(awake_seconds(config)) if awake_seconds(config) > 0 else None
        awake_until = time.time() + awake_seconds(config)
        last_check = time.time()
        lid = _Lid()
        while True:
            now = time.time()
            if (
                now - last_check > SLEEP_GAP_SECONDS
            ):  # the clock jumped: the Mac was asleep, so say why it was quiet
                gap = round((now - last_check) / 60)
                note(home, "info", "the Mac was asleep", project=key, minutes=gap)
                with contextlib.suppress(KeelError):
                    send(
                        config,
                        home,
                        None,
                        f"💤 The Mac was asleep for about {max(1, gap)} min; listening again ({key}).",
                        api,
                    )
            last_check = now
            lid.look(config, home, key, api)
            texts = take_inbox_items(home, key)
            if texts:
                return texts, "reply"
            remaining = deadline - time.time()
            if remaining <= 0:
                return [], "timeout"
            if "keep" in take_control(home, key):
                deadline = time.time() + minutes * 60
                register_waiting(home, key, minutes)
                if awake is not None:
                    awake.release()
                awake = hold_awake(awake_seconds(config)) if awake_seconds(config) > 0 else None
                awake_until = time.time() + awake_seconds(config)
            if awake is not None and time.time() > awake_until:
                awake.release()
                awake = None  # the window ended: let the Mac sleep, and say so once
                note(home, "info", "stopped holding the Mac awake", project=key)
                with contextlib.suppress(KeelError):
                    send(
                        config,
                        home,
                        None,
                        f"💤 No message for {config.awake_minutes} min, so I let the Mac sleep ({key}). "
                        "Send /keep to hold it awake again.",
                        api,
                    )
            config = (
                load_config(home) or config
            )  # a setting changed while waiting takes effect at once
            if is_paused(home):
                return [], "paused"
            if (here or person_is_here)(config):
                return [], "back"
            polled = poll_once(
                config,
                home,
                timeout=min(LONG_POLL, max(0, int(remaining))) if tick >= 1 else 0,
                api=api,
            )
            texts = take_inbox_items(home, key)
            if texts:
                return texts, "reply"
            if not polled or tick < 1:
                time.sleep(min(tick, max(0.0, remaining)))
    finally:
        if awake is not None:
            awake.release()
        unregister_waiting(home, key)


# -- the hook ----------------------------------------------------------------------------------------------------------


def last_reply(payload: dict[str, Any]) -> str:
    """Claude's last message: given by the hook, or read from the end of the transcript."""
    given = payload.get("last_assistant_message")
    if isinstance(given, str) and given.strip():
        return given.strip()
    path = payload.get("transcript_path")
    if not isinstance(path, str):
        return ""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        entry = _read_json_text(line)
        message = entry.get("message") if isinstance(entry, dict) else None
        if (
            isinstance(entry, dict)
            and entry.get("type") == "assistant"
            and isinstance(message, dict)
        ):
            content = message.get("content")
            if isinstance(content, str):
                return content.strip()
            parts = [
                b.get("text", "")
                for b in content or []
                if isinstance(b, dict) and b.get("type") == "text"
            ]
            if any(p.strip() for p in parts):
                return "\n".join(p.strip() for p in parts if p.strip())
    return ""


def turn_seconds(payload: dict[str, Any]) -> float | None:
    """How long the turn that just ended took: from the last thing the person typed (in the transcript) until now."""
    path = payload.get("transcript_path")
    if not isinstance(path, str):
        return None
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        entry = _read_json_text(line)
        message = entry.get("message") if isinstance(entry, dict) else None
        if not (
            isinstance(entry, dict) and entry.get("type") == "user" and isinstance(message, dict)
        ):
            continue
        content = message.get("content")
        typed = isinstance(content, str) or any(
            isinstance(b, dict) and b.get("type") == "text" for b in content or []
        )
        if not typed:
            continue  # a tool's result, not the person
        try:
            began = datetime.datetime.fromisoformat(
                str(entry.get("timestamp", "")).replace("Z", "+00:00")
            )
        except ValueError:
            return None
        return max(0.0, (datetime.datetime.now(datetime.UTC) - began).total_seconds())
    return None


def _took(seconds: float | None) -> str:
    if seconds is None or seconds < 60:
        return ""
    minutes = int(seconds // 60)
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h{minutes % 60:02d}m"


def _header(icon: str, cwd: str, seconds: float | None = None) -> str:
    where = project_of(cwd)
    branch = branch_of(cwd)
    when = datetime.datetime.now().strftime("%H:%M")
    took = _took(seconds)
    return (
        f"{icon} {where}"
        + (f"/{branch}" if branch else "")
        + (f" · {took}" if took else "")
        + f" · {when}"
    )


def _ping(config: Config, home: Path, payload: dict[str, Any], api: Api) -> str:
    cwd = str(payload.get("cwd") or os.getcwd())
    key = slug(project_of(cwd))
    event = payload.get("hook_event_name")
    if event == "Notification":
        text = _header("⏸", cwd) + "\n\n" + (str(payload.get("message") or "needs you"))
    elif event == "StopFailure":
        limited = any(
            w in json.dumps(payload, default=str).lower() for w in ("limit", "quota", "rate")
        )
        text = _header("⏳" if limited else "⚠️", cwd) + (
            "\n\nA usage limit was reached." if limited else "\n\nThe turn ended on an error."
        )
    else:
        reply = last_reply(payload)
        icon = "❓" if reply.rstrip().endswith("?") else "✅"
        header = _header(icon, cwd, turn_seconds(payload))
        if config.detail == "full" and reply:
            send_rich(config, home, key, header, reply[:MAX_REPLY], api, cwd=cwd)
            return key
        text = header + "\n\nDone."
    send(config, home, key, text, api, cwd=cwd)
    return key


def send_rich(
    config: Config,
    home: Path,
    key: str,
    header: str,
    markdown: str,
    api: Api,
    cwd: str | None = None,
) -> list[int]:
    """Send a reply of Claude's as formatted Telegram text (bold header, then its Markdown turned into the tags
    Telegram understands). If Telegram refuses the formatting, send the same words as plain text instead."""
    if config.chat_addon:  # it takes plain words
        return send(
            config, home, key, f"{header}\n\n{notify_format.to_plain(markdown)}", api, cwd=cwd
        )
    ids: list[int] = []
    try:
        for index, part in enumerate(notify_format.to_html(markdown) or [""]):
            text = f"<b>{notify_format.escape(header)}</b>\n\n{part}" if index == 0 else part
            sent = _post(
                config, home, api, key, "sendMessage", {"text": text, "parse_mode": "HTML"}
            )
            if isinstance(sent, dict) and "message_id" in sent:
                ids.append(int(sent["message_id"]))
    except SendError as error:
        if ids or "code 400" not in str(error):
            raise  # something other than a formatting refusal, or part of it is already there
        note(home, "warn", "formatted message refused, sent as plain text", error=str(error))
        return send(
            config, home, key, f"{header}\n\n{notify_format.to_plain(markdown)}", api, cwd=cwd
        )
    if ids:
        _remember_sent(home, ids, key, cwd)
    return ids


def _block(texts: list[str], key: str) -> dict[str, Any]:
    said = "\n\n".join(texts)
    shown = " ".join(said.split())
    return {
        "systemMessage": f"📲 Telegram reply for {key}: {shown[:120]}{'…' if len(shown) > 120 else ''}",
        "decision": "block",
        "reason": f"The user replied from their phone (project {key}). Treat this as their next instruction:\n\n{said}",
    }


def handle(
    payload: dict[str, Any],
    home: Path | None = None,
    *,
    tick: float = 1.0,
    wait_minutes: float | None = None,
    permission_wait: float | None = None,
) -> dict[str, Any] | None:
    """Run one Claude Code hook event. Returns what to print for Claude Code (or None), and never raises."""
    if os.environ.get("KEEL_ACTOR") == "crew":
        return None  # a headless crew agent: the crew asks its own questions, and a wait here would eat its turn
    home = home or user_dir()
    event = str(payload.get("hook_event_name"))
    started = time.time()
    session = str(payload.get("session_id") or "")
    try:
        from keel import unattended

        if event == "SessionEnd":
            unattended.closed(home, session)
            return None
        config = load_config(home)
        cwd = str(payload.get("cwd") or os.getcwd())
        if (
            config is None
            or is_paused(home)
            or str(Path(cwd).resolve()) in config.muted
            or event not in HANDLED
        ):
            return None
        key = slug(project_of(cwd))
        stop_typing(home, key)  # a hook run means Claude's turn has ended (or needs the person)
        unattended.saw(home, session, key)
        note(
            home,
            "info",
            f"hook {event}",
            project=key,
            session=str(payload.get("session_id", ""))[:8],
        )
        api = open_api(config, home)
        if event == "PermissionRequest":
            long = unattended.chosen(home, session)
            usual = unattended.LONG_WAIT if long else PERMISSION_SECONDS
            return handle_permission(
                config,
                home,
                payload,
                api,
                seconds=usual if permission_wait is None else permission_wait,
                tick=tick,
                session=session if long else "",
            )
        _ping(config, home, payload, api)
        note(home, "info", "ping sent", project=key, ms=round((time.time() - started) * 1000))
        if event != "Stop":
            return None
        with contextlib.suppress(KeelError):
            poll_once(
                config, home, timeout=0, api=api
            )  # route what arrived while nobody was waiting
        queued = take_inbox_items(home, key)
        if queued:
            note(home, "info", "reply delivered", project=key, source="inbox", messages=len(queued))
            _acknowledge(config, home, key, api, queued)
            return _block([i["text"] for i in queued], key)
        minutes = config.listen_minutes if wait_minutes is None else wait_minutes
        if minutes <= 0:
            return None
        if background_active(payload):
            note(home, "info", "not waiting", project=key, why="background work is running")
            return None
        if _here(config, home, session):
            note(
                home,
                "info",
                "not waiting",
                project=key,
                why="you are at the keyboard",
                idle=idle_seconds(),
            )
            return None
        note(home, "info", "waiting for a reply", project=key, minutes=minutes)
        items, outcome = wait_for_reply(
            config,
            home,
            key,
            minutes,
            tick=tick,
            api=api,
            here=lambda latest: _here(latest, home, session),
        )
        if outcome == "back":
            note(home, "info", "you came back, stopped waiting", project=key)
        elif outcome == "timeout":
            note(home, "info", "no reply in time", project=key)
            unattended.turn_off(home, session, "its wait for your reply ran out")
            with contextlib.suppress(KeelError):
                send(
                    config,
                    home,
                    key,
                    f"⌛ No reply in {max(1, round(minutes))} min: stopped listening for {key}. "
                    "Anything you send now waits for its next stop.",
                    api,
                )
        if items:
            note(
                home,
                "info",
                "reply delivered",
                project=key,
                source="live",
                messages=len(items),
                ms=round((time.time() - started) * 1000),
            )
            _acknowledge(config, home, key, api, items)
            return _block([i["text"] for i in items], key)
    except (KeelError, OSError, ValueError) as error:  # a failing notifier must never stop Claude
        note(home, "error", f"{event} failed", error=str(error))
    return None


def _summarize_tool(payload: dict[str, Any]) -> str:
    tool = str(payload.get("tool_name", "a tool"))
    given = payload.get("tool_input")
    given = given if isinstance(given, dict) else {}
    target = next(
        (str(given[k]) for k in ("command", "file_path", "url", "path", "pattern") if given.get(k)),
        json.dumps(given, default=str),
    )
    return f"{tool}: {' '.join(target.split())[:300]}"


def _edit(config: Config, api: Api, message_id: Any, text: str, chat_id: str | None = None) -> None:
    if isinstance(message_id, int):
        with contextlib.suppress(KeelError):
            api.call(
                "editMessageText",
                {"chat_id": chat_id or config.chat_id, "message_id": message_id, "text": text},
                timeout=API_TIMEOUT,
            )


def handle_permission(
    config: Config,
    home: Path,
    payload: dict[str, Any],
    api: Api,
    *,
    seconds: float,
    tick: float,
    session: str = "",
) -> dict[str, Any] | None:
    """Ask on Telegram whether Claude may do what it is asking for, and answer Claude Code with the tap. Only while the
    person is away; at the keyboard, on timeout, on an error or on Esc it says nothing, so the normal prompt on the
    Mac appears. Never allows anything by itself. `session` is given for one with Unattended mode: it asks even when
    permission buttons are otherwise off, and goes back to the terminal when the lid is opened or the mode ends."""
    from keel import unattended

    cwd = str(payload.get("cwd") or os.getcwd())
    key = slug(project_of(cwd))
    was_closed = False

    def back() -> bool:
        nonlocal was_closed
        if not session:
            return person_is_here(config)
        closed = unattended.lid_closed()
        opened = was_closed and closed is False
        was_closed = was_closed or closed is True
        return opened or (closed is not True and person_is_here(config))

    if not (config.permissions or session) or back():
        return None
    request = secrets.token_hex(4)
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "✅ Allow", "callback_data": f"perm:{request}:allow"},
                {"text": "❌ Deny", "callback_data": f"perm:{request}:deny"},
            ]
        ]
    }
    card = _header("🔐", cwd) + "\n\n" + _summarize_tool(payload)
    place = destination(config, home, api, key)
    sent = _post(
        config, home, api, key, "sendMessage", {"text": card, "reply_markup": keyboard}, place
    )
    message_id = sent.get("message_id") if isinstance(sent, dict) else None
    _write(_state(home, "perm", f"{request}.pending"), "pending\n")
    note(home, "info", "permission asked", project=key, tool=payload.get("tool_name"))
    deadline = time.time() + seconds
    decision_file = _state(home, "perm", f"{request}.decision")
    try:
        while True:
            decided = _read_json(decision_file, {}).get("decision")
            if decided:
                allowed = decided == "allow"
                _edit(
                    config,
                    api,
                    message_id,
                    card + ("\n\n✅ Allowed" if allowed else "\n\n❌ Denied"),
                    place["chat_id"],
                )
                note(home, "info", "permission answered", project=key, decision=decided)
                answer: dict[str, Any] = (
                    {"behavior": "allow"}
                    if allowed
                    else {"behavior": "deny", "message": "Denied from your phone"}
                )
                return {
                    "hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": answer}
                }
            if time.time() >= deadline:
                _edit(
                    config,
                    api,
                    message_id,
                    card + "\n\n⌛ Request expired: the terminal will ask as usual",
                    place["chat_id"],
                )
                note(home, "info", "permission expired", project=key)
                return None
            off = bool(session) and not unattended.chosen(home, session)
            if off or back():
                why = "Unattended mode is off" if off else "You are back"
                _edit(
                    config,
                    api,
                    message_id,
                    card + f"\n\n↩️ {why}: answer it in the terminal",
                    place["chat_id"],
                )
                note(home, "info", "permission handed back to the terminal", project=key)
                return None
            wait = min(LONG_POLL, max(0, int(deadline - time.time()))) if tick >= 1 else 0
            polled = poll_once(config, home, timeout=wait, api=api)
            if session:
                unattended.saw(home, session, key)  # waiting is not silence
            if not polled or tick < 1:
                time.sleep(min(tick, max(0.0, deadline - time.time())))
    finally:
        _state(home, "perm", f"{request}.pending").unlink(missing_ok=True)
        decision_file.unlink(missing_ok=True)


def _acknowledge(
    config: Config, home: Path, key: str, api: Api, items: list[dict[str, Any]]
) -> None:
    """Show the person their message reached Claude: 👀 (seen) becomes 👌 on their own message, no text. Then show
    that Claude is working: "typing" until the next hook run for this project ends it."""
    for item in items:
        _react(config, api, item.get("id"), "👌", item.get("chat"))
    start_typing(home, key)


def start_typing(home: Path, key: str) -> None:
    """Start the small background poller for the project: typing while Claude works, and it receives messages."""
    start_companion(home, key)


def stop_typing(home: Path, key: str) -> None:
    stop_companion(home, key)


def _progress_text(home: Path, key: str, started: float) -> str:
    seen = _read_json(progress_file(home, key), {})
    seen = seen if isinstance(seen, dict) else {}
    seconds = int(time.time() - started)
    text = f"⚙️ {key} · working {seconds // 60}m{seconds % 60:02d}s"
    steps = int(seen.get("steps", 0) or 0)
    if steps:
        text += f" · {steps} steps"
    if seen.get("tool"):
        text += f"\nnow: {seen['tool']}"
    return text


def typing_loop(
    home: Path, key: str, tick: float = TYPING_TICK, limit: float = TYPING_MAX_SECONDS
) -> None:
    """The background poller for one project, for as long as Claude works: show "typing" and one progress message
    (edited in place, removed at the end) while the person is away, and read Telegram so a message sent now is received
    (and marked 👀) at once and waits for the next tool call. It ends when its file is removed (the next Stop), when
    Keel is paused, or at the limit."""
    config = load_config(home)
    if config is None:
        return
    api = open_api(config, home)
    mine = str(os.getpid())
    started = time.time()
    deadline = started + limit
    progress_id: int | None = None
    progress_chat = config.chat_id
    shown, last_edit = "", 0.0
    try:
        while time.time() < deadline:
            began = time.time()
            try:
                if typing_file(home, key).read_text().strip() != mine:
                    return  # stopped, or replaced by a newer loop
            except OSError:
                return
            config = (
                load_config(home) or config
            )  # a setting changed while it ran takes effect at once
            if is_paused(home):
                break
            if not person_is_here(config):
                place = destination(config, home, api, key)
                with contextlib.suppress(KeelError):
                    api.call(
                        "sendChatAction",
                        {**place, "action": "typing"},
                        timeout=API_TIMEOUT,
                    )
                if config.progress and began - last_edit >= PROGRESS_EVERY:
                    last_edit = began
                    text = _progress_text(home, key, started)
                    with contextlib.suppress(KeelError):
                        if progress_id is None:
                            sent = _post(
                                config,
                                home,
                                api,
                                key,
                                "sendMessage",
                                {"text": text, "disable_notification": True},
                                place,
                            )
                            progress_id = sent.get("message_id") if isinstance(sent, dict) else None
                            progress_chat = place["chat_id"]
                            shown = text
                        elif text != shown:
                            api.call(
                                "editMessageText",
                                {
                                    "chat_id": progress_chat,
                                    "message_id": progress_id,
                                    "text": text,
                                },
                                timeout=API_TIMEOUT,
                            )
                            shown = text
            if config.midturn:
                with contextlib.suppress(KeelError):
                    poll_once(config, home, timeout=min(3, max(0, int(tick) - 1)), api=api)
            time.sleep(max(0.02, tick - (time.time() - began)))
    finally:
        if progress_id is not None:  # the stop ping carries the result: leave the history clean
            with contextlib.suppress(KeelError):
                api.call(
                    "deleteMessage",
                    {"chat_id": progress_chat, "message_id": progress_id},
                    timeout=API_TIMEOUT,
                )
    stop_typing(home, key)


def deliver_midturn(payload: dict[str, Any], home: Path) -> dict[str, Any] | None:
    """After a tool call: a /stop from the phone halts Claude; a message that arrived while it works is added to what
    Claude knows, as the person's own words, and marked 👌. Returns what Claude Code should read, or None."""
    config = load_config(home)
    cwd = str(payload.get("cwd") or os.getcwd())
    if (
        config is None
        or not config.midturn
        or is_paused(home)
        or str(Path(cwd).resolve()) in config.muted
    ):
        return None
    key = slug(project_of(cwd))
    if "stop" in take_control(home, key):
        note(home, "info", "stopped from the phone", project=key)
        return {"continue": False, "stopReason": "Stopped from your phone (/stop)"}
    items = take_inbox_items(home, key)
    if not items:
        return None
    api = open_api(config, home)
    for item in items:
        _react(config, api, item.get("id"), "👌", item.get("chat"))
    note(home, "info", "message handed over mid-turn", project=key, messages=len(items))
    said = "\n\n".join(i["text"] for i in items)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": (
                f"The user sent this from their phone while you were working (project {key}). Treat it as their "
                f"message to you now, and answer it in your next reply:\n\n{said}"
            ),
        }
    }


# -- Claude Code settings -------------------------------------------------------------------------------------------------


def _is_ours(command: Any) -> bool:
    return isinstance(command, str) and (
        command.rstrip().endswith(" " + HOOK_MARK) or command.rstrip().endswith(" " + FAST_MARK)
    )


def _settings(existing: str) -> dict[str, Any]:
    try:
        settings: Any = json.loads(existing) if existing.strip() else {}
    except json.JSONDecodeError as error:
        raise ValueError("settings.json is not valid JSON; fix it by hand first") from error
    if not isinstance(settings, dict):
        raise ValueError("settings.json is not a JSON object; fix it by hand first")
    return settings


FAST_MARK = "-m keel.hookfast"
MIDTURN_EVENTS = ("UserPromptSubmit", "PostToolUse")


def _drop_ours(hooks: dict[str, Any], event: str) -> None:
    """Take Keel's own entries out of one event; the person's own stay."""
    groups = hooks.get(event)
    if not isinstance(groups, list):
        return
    kept = []
    for group in groups:
        if not isinstance(group, dict):
            kept.append(group)
            continue
        inner = [
            h
            for h in group.get("hooks", [])
            if not (isinstance(h, dict) and _is_ours(h.get("command")))
        ]
        if inner:
            kept.append({**group, "hooks": inner})
    if kept:
        hooks[event] = kept
    else:
        del hooks[event]


def install_hooks(
    existing: str,
    keel: str,
    listen_minutes: int,
    permissions: bool = False,
    prune: bool = False,
    midturn: bool = False,
    python: str | None = None,
) -> str:
    """The Claude Code settings text with Keel's notify hooks added once, beside the user's own: stop, notification
    and failure; permission prompts when asked; and, for messages that arrive while Claude works, a prompt hook and a
    hook after each tool call (a small quick module). With `prune`, an optional set that is off is taken out. Anything
    it does not understand is refused (ValueError), never overwritten."""
    settings = _settings(existing)
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(
            "settings.json has a hooks entry that is not an object; fix it by hand first"
        )
    command = f"{keel} {HOOK_MARK}"
    fast = f"{python or sys.executable} {FAST_MARK}"
    if prune and not midturn:
        for event in MIDTURN_EVENTS:
            _drop_ours(hooks, event)
    if prune and not permissions:
        _drop_ours(hooks, "PermissionRequest")
    wanted = (
        *EVENTS,
        "SessionEnd",
        *(["PermissionRequest"] if permissions else []),
        *(MIDTURN_EVENTS if midturn else ()),
    )
    for event in wanted:
        groups = hooks.setdefault(event, [])
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            raise ValueError(f"settings.json has a {event} entry that is not a list of groups")
        timeout = (
            listen_minutes * 60 + 60
            if event == "Stop"
            else _long_wait() + 30
            if event == "PermissionRequest"
            else 10
            if event in MIDTURN_EVENTS
            else 20
        )
        ours = [
            h
            for g in groups
            for h in g.get("hooks", [])
            if isinstance(h, dict) and _is_ours(h.get("command"))
        ]
        if ours:
            if event == "PermissionRequest":  # an earlier install cut a long wait short
                for hook in ours:
                    hook["timeout"] = timeout
            continue
        entry = fast if event in MIDTURN_EVENTS else command
        groups.append({"hooks": [{"type": "command", "command": entry, "timeout": timeout}]})
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def remove_hooks(existing: str) -> str:
    """The settings text without Keel's notify hooks; the user's own entries stay."""
    settings = _settings(existing)
    hooks = settings.get("hooks")
    if isinstance(hooks, dict):
        for event in list(hooks):
            groups = hooks[event]
            if not isinstance(groups, list):
                continue
            kept = []
            for group in groups:
                if not isinstance(group, dict):
                    kept.append(group)
                    continue
                inner = [
                    h
                    for h in group.get("hooks", [])
                    if not (isinstance(h, dict) and _is_ours(h.get("command")))
                ]
                if inner:
                    kept.append({**group, "hooks": inner})
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
        if not hooks:
            del settings["hooks"]
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
