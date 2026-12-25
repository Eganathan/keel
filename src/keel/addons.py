"""Add-ons: a small program of the owner's that connects Keel to something Keel does not know, such as a git host, a
chat or a memory. It lives in the user's own Keel folder, never in a project, and is not kept running: Keel starts it
for one question (JSON in, JSON out) and it ends. Nothing of it runs before the owner has allowed exactly these
files, and a changed file needs a new yes. See docs/addons.md."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.projectkey import user_dir
from keel.secrets import SecretRef, resolve

FOLDER, MANIFEST, STATE = "addons", "addon.json", "addons.json"
OURS = "keel"  # the source of one that came with Keel
PROVIDES = {
    "code": "issues and pull requests of a git host",
    "chat": "questions, replies and buttons on your phone",
    "briefing": "a few lines your agents read when a session starts",
}
MAX_FILES, MAX_BYTES = 200, 2_000_000
ANSWER = 2_000_000  # characters of one answer
SECONDS = 20.0
_NAME = re.compile(r"[a-z][a-z0-9-]{0,40}")
_SETTING = re.compile(r"[A-Z][A-Z0-9_]{0,60}")
_HOST = re.compile(r"[a-z0-9][a-z0-9.-]*\.[a-z0-9-]+")
# what a program needs to run at all; every other variable of the owner's stays with the owner
_PASSED = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "SSL_CERT_FILE", "HTTPS_PROXY",
           "https_proxy", "NO_PROXY", "no_proxy")  # fmt: skip


class AddonError(KeelError):
    """An add-on did not answer as it should. What it said is shown, never its settings."""


@dataclass(frozen=True)
class Setting:
    name: str
    about: str
    secret: bool
    optional: bool = False
    steps: tuple[str, ...] = ()  # how to get it, one after the other
    link: str = ""  # the page where it is made


@dataclass(frozen=True)
class Addon:
    name: str
    folder: Path
    title: str = ""
    about: str = ""
    run: list[str] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)
    settings: list[Setting] = field(default_factory=list)
    problem: str = ""


def _home() -> Path:
    return user_dir() / FOLDER


def _state() -> dict[str, Any]:
    try:
        found = json.loads((user_dir() / STATE).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(name: str, **changed: Any) -> None:
    state = _state()
    entry = {**state.get(name, {}), **changed}
    path = user_dir() / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{STATE}.tmp")
    draft.write_text(json.dumps({**state, name: entry}, indent=2) + "\n", encoding="utf-8")
    draft.chmod(0o600)
    draft.replace(path)


def _texts(raw: Any, what: str) -> list[str]:
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise ValidationError(f"{MANIFEST}: {what} is a list of text")
    return list(raw)


def read(folder: Path) -> Addon:
    """The add-on in a folder. Raises ValidationError in plain words when its manifest is not right."""
    try:
        raw = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except OSError:
        raise ValidationError(f"there is no {MANIFEST} in {folder.name}") from None
    except ValueError:
        raise ValidationError(f"{MANIFEST} is not valid JSON") from None
    if not isinstance(raw, dict) or raw.get("keel_addon") != 1:
        raise ValidationError(f'{MANIFEST} starts with "keel_addon": 1')
    name = str(raw.get("name", ""))
    if not _NAME.fullmatch(name):
        raise ValidationError(f"{MANIFEST}: name is small letters, numbers and dashes")
    run, provides = _texts(raw.get("run"), "run"), _texts(raw.get("provides"), "provides")
    if not run or not provides or set(provides) - set(PROVIDES):
        raise ValidationError(f"{MANIFEST}: provides is any of {', '.join(PROVIDES)}")
    hosts = _texts(raw.get("hosts", []), "hosts")
    if any(not _HOST.fullmatch(h) for h in hosts):
        raise ValidationError(f"{MANIFEST}: hosts are names such as git.example.com")
    settings = []
    for one in raw.get("settings", []):
        if not isinstance(one, dict) or not _SETTING.fullmatch(str(one.get("name", ""))):
            raise ValidationError(f"{MANIFEST}: a setting has a NAME in capitals")
        if one["name"] in _PASSED or one["name"].startswith(("LD_", "DYLD_", "PYTHON")):
            raise ValidationError(f"{MANIFEST}: {one['name']} is not a setting's name")
        link = str(one.get("link") or "")
        if link and not re.fullmatch(r"https://[^\s\"'<>]{1,500}", link):
            raise ValidationError(f"{MANIFEST}: link of {one['name']} is an https address")
        settings.append(
            Setting(
                one["name"],
                str(one.get("about", "")),
                one.get("secret") is True,
                one.get("optional") is True,
                tuple(_texts(one.get("steps", []), "steps")),
                link,
            )
        )
    title, about = str(raw.get("title") or name)[:80], str(raw.get("about") or "")[:300]
    return Addon(name, folder, title, about, run, provides, hosts, settings)


def files(folder: Path) -> list[Path]:
    found = []
    for path in sorted(folder.rglob("*")):
        parts = path.relative_to(folder).parts
        if "__pycache__" in parts:
            continue
        if path.is_symlink():
            raise ValidationError(f"{path.name} is a link: an add-on holds only its own files")
        if path.is_file():
            found.append(path)
    if len(found) > MAX_FILES or sum(p.stat().st_size for p in found) > MAX_BYTES:
        raise ValidationError(f"an add-on is at most {MAX_FILES} files and 2 MB")
    return found


def digest(folder: Path) -> str:
    """One hash over every file, by name and content: what the owner's yes is for."""
    total = hashlib.sha256()
    for path in files(folder):
        data = path.read_bytes()
        name = path.relative_to(folder).as_posix().encode()
        total.update(b"%d:%b%d:%b" % (len(name), name, len(data), data))
    return total.hexdigest()


def installed() -> list[Addon]:
    found = []
    for folder in sorted(_home().glob("*")) if _home().is_dir() else []:
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        try:
            addon = read(folder)
            if addon.name != folder.name:
                raise ValidationError(f"its folder must be called {addon.name}")
        except ValidationError as error:
            addon = Addon(folder.name, folder, title=folder.name, problem=str(error))
        found.append(addon)
    return found


def get(name: str) -> Addon:
    for addon in installed():
        if addon.name == name:
            return addon
    raise NotFoundError(f"there is no add-on called {name}")


def status(addon: Addon) -> str:
    """broken, new, changed, off or on."""
    entry = _state().get(addon.name, {})
    if addon.problem:
        return "broken"
    if not entry.get("allowed"):
        return "new"
    try:
        if entry["allowed"] != digest(addon.folder):
            return "changed"
    except (OSError, ValidationError):
        return "broken"
    return "off" if entry.get("off") else "on"


def allow(name: str, seen: str) -> None:
    """The owner's yes to the files they were shown, and to no others."""
    addon = get(name)
    if addon.problem:
        raise ValidationError(addon.problem)
    if digest(addon.folder) != seen:
        raise ValidationError("its files changed since you looked: look again")
    _save(name, allowed=seen, off=False)


def switch(name: str, on: bool) -> None:
    get(name)
    _save(name, off=not on)


def install(source: str) -> Addon:
    """Copy an add-on from a folder or an https git address into the owner's Keel folder. Nothing of it runs."""
    _home().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=_home(), prefix=".new-") as temporary:
        draft = Path(temporary) / "addon"
        if source.startswith("https://"):
            command = ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never",
                       "-c", "protocol.https.allow=always", "clone", "--quiet", "--depth", "1",
                       "--", source, str(draft)]  # fmt: skip
            env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
            try:
                done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
            except (OSError, subprocess.TimeoutExpired):
                raise ValidationError("the add-on could not be fetched") from None
            if done.returncode:
                said = (done.stderr.strip().splitlines() or ["no reason given"])[-1][:200]
                raise ValidationError(f"the add-on could not be fetched: {said}")
            shutil.rmtree(draft / ".git", ignore_errors=True)
        else:
            origin = Path(source).expanduser()
            if not (origin / MANIFEST).is_file():
                raise ValidationError(f"there is no {MANIFEST} in {source}")
            files(origin)  # its size and links, before anything is copied
            shutil.copytree(origin, draft, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        files(draft)
        addon = read(draft)
        target = _home() / addon.name
        if target.is_symlink():
            raise ValidationError(f"{addon.name} is a link in your add-ons folder: remove it first")
        shutil.rmtree(target, ignore_errors=True)
        draft.replace(target)
        if _state().get(addon.name, {}).get("source") != source:
            _save(
                addon.name, values={}, source=source
            )  # another program does not get these settings
    return get(addon.name)


def ready() -> dict[str, Path]:
    """The add-ons that come with Keel, by name. They are used only once the owner turns one on."""
    for base in (Path(__file__).parent / "_examples", Path(__file__).parents[2] / "examples"):
        if (base / FOLDER).is_dir():
            return {p.parent.name: p.parent for p in sorted((base / FOLDER).glob(f"*/{MANIFEST}"))}
    return {}


def turn_on(name: str) -> Addon:
    """Install one that comes with Keel and allow it: its files are Keel's own, and the owner pressed the button."""
    if name not in ready():
        raise NotFoundError(f"no add-on called {name} comes with Keel")
    source = ready()[name]
    here = _home() / name
    if here.is_dir() and not (ours(name) and digest(here) == _state()[name].get("allowed")):
        raise ConflictError(f"you have a {name} of your own: remove it first")
    kept = _state().get(name, {}).get("values", {})
    addon = install(str(source))
    allow(name, digest(addon.folder))
    _save(name, values=kept, source=OURS)
    return get(name)


def ours(name: str) -> bool:
    return bool(_state().get(name, {}).get("source") == OURS)


def newer(addon: Addon) -> bool:
    """Whether Keel now comes with another version of the one it installed, which nobody edited since."""
    source = ready().get(addon.name)
    if not ours(addon.name) or status(addon) not in {"on", "off"}:
        return False
    try:
        return bool(source) and digest(source) != digest(addon.folder)  # type: ignore[arg-type]
    except (OSError, ValidationError):
        return False


def remove(name: str) -> None:
    addon = get(name)
    shutil.rmtree(addon.folder)
    state = _state()
    state.pop(name, None)
    (user_dir() / STATE).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


# -- settings ---------------------------------------------------------------------------------------------------------


def set_value(name: str, setting: str, value: str) -> None:
    """A plain value, or for a secret only where it is kept: env:NAME, keychain:NAME, or NAME for the first."""
    known = {s.name: s for s in get(name).settings}
    if setting not in known:
        raise NotFoundError(f"{name} has no setting {setting}")
    if value and known[setting].secret:
        value = f"env:{value}" if _SETTING.fullmatch(value) else value
        # what was typed may be the secret itself: it is not repeated, and not kept as a name
        if not re.fullmatch(
            r"env:[A-Za-z_][A-Za-z0-9_]{0,60}|keychain:[A-Za-z0-9_.-]{1,60}", value
        ):
            raise ValidationError(
                f"write the name it is kept under, such as {setting}, not the secret itself"
            )
    values = dict(_state().get(name, {}).get("values", {}))
    values.pop(setting, None)
    _save(name, values={**values, setting: value} if value else values)


def value_of(addon: Addon, setting: Setting) -> tuple[str, bool]:
    """(what is shown: a value, or where a secret is kept, whether it is there)"""
    kept = str(_state().get(addon.name, {}).get("values", {}).get(setting.name, ""))
    if not setting.secret:
        return kept, bool(kept)
    # with nothing said, both places it may be saved in under its own name
    places = [kept] if kept else [f"env:{setting.name}", f"keychain:{setting.name}"]
    for where in places:
        try:
            if resolve(SecretRef.parse(where)):
                return where, True
        except KeelError:
            continue
    return places[0], False


def _environment(addon: Addon) -> tuple[dict[str, str], list[str]]:
    env = {k: os.environ[k] for k in _PASSED if k in os.environ}
    secret = []
    for setting in addon.settings:
        shown, there = value_of(addon, setting)
        if not there:
            continue
        env[setting.name] = resolve(SecretRef.parse(shown)) if setting.secret else shown
        if setting.secret:
            secret.append(env[setting.name])
    return env, secret


# -- asking one -------------------------------------------------------------------------------------------------------


# Keel's own Python, which knows the machine's certificates: the `python3` on a Mac often has none
_BOOT = (
    "import runpy, sys, truststore; truststore.inject_into_ssl(); sys.argv = sys.argv[1:]; "
    "runpy.run_path(sys.argv[0], run_name='__main__')"
)


def _command(run: list[str]) -> list[str]:
    if run[0] in {"python", "python3"} and len(run) > 1 and run[1].endswith(".py"):
        return [sys.executable, "-c", _BOOT, *run[1:]]
    return run


def ask(addon: Addon, call: str, args: dict[str, Any], seconds: float = SECONDS) -> Any:
    """One question, one answer: `{"call": ..., "args": ...}` goes in, `{"ok": true, "result": ...}` comes out."""
    if (now := status(addon)) != "on":
        raise AddonError(f"{addon.title} is not in use ({now}): see Add-ons")
    env, secret = _environment(addon)

    def clean(text: str) -> str:
        for value in secret:
            text = text.replace(value, "[removed]")
        return " ".join(text.split())[:300]

    try:
        done = subprocess.run(
            _command(addon.run),
            cwd=addon.folder,
            env={**env, "PYTHONDONTWRITEBYTECODE": "1"},
            input=json.dumps({"call": call, "args": args}),
            capture_output=True,
            text=True,
            timeout=seconds,
        )
    except subprocess.TimeoutExpired:
        raise AddonError(f"{addon.title} did not answer in {seconds:.0f} seconds") from None
    except (OSError, UnicodeDecodeError) as error:
        raise AddonError(f"{addon.title} could not be run: {clean(str(error))}") from None
    try:
        if len(done.stdout) > ANSWER:
            raise ValueError
        answer = json.loads(done.stdout)
        if answer["ok"] is True:
            return answer.get("result")
        said = str(answer.get("error") or "it gave no reason")
    except (ValueError, KeyError, TypeError):
        said = done.stderr.strip()[-300:] or "its answer was not JSON"
    raise AddonError(f"{addon.title}: {clean(said)}")


def providing(what: str) -> list[Addon]:
    return [a for a in installed() if what in a.provides and status(a) == "on"]


def check(addon: Addon) -> str:
    """What the add-on says of itself: proof that it runs and its settings work."""
    said = ask(addon, "check", {})
    return str(said or "It works.")[:300]


# -- chat: the same few calls the bridge makes to Telegram -------------------------------------------------------------


def _number(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise AddonError("a chat add-on names a message by a number") from None


class ChatApi:
    """Stands where the Telegram API stands in the bridge, so every question, button and reply works the same."""

    def __init__(self, addon: Addon, me: str, ask_it: Callable[..., Any] = ask) -> None:
        self.addon, self.me, self._ask = addon, me, ask_it

    def call(self, method: str, payload: dict[str, Any], timeout: float = 15) -> Any:
        if method in {"sendMessage", "editMessageText"}:
            rows = (payload.get("reply_markup") or {}).get("inline_keyboard") or []
            buttons = [
                [
                    {"text": b["text"], "data": b["callback_data"]}
                    for b in row
                    if b.get("callback_data")
                ]
                for row in rows
            ]
            text = str(payload.get("text", ""))
            if method == "editMessageText":
                args = {"id": payload.get("message_id"), "text": text, "buttons": buttons}
                self._ask(self.addon, "chat.edit", args, timeout)
                return True
            sent = self._ask(self.addon, "chat.send", {"text": text, "buttons": buttons}, timeout)
            return {"message_id": _number((sent or {}).get("id"))}
        if method == "getUpdates":
            args = {"after": payload.get("offset", 0), "wait": payload.get("timeout", 0)}
            found = self._ask(self.addon, "chat.poll", args, timeout)
            return [self._update(one) for one in found or []]
        if method == "getMe":
            return {"first_name": self.addon.title, "username": self.addon.name}
        if method == "deleteMessage":
            self._ask(self.addon, "chat.delete", {"id": payload.get("message_id")}, timeout)
            return True
        if method in {"sendRichMessage", "createForumTopic"}:
            raise AddonError(f"{self.addon.title} has no {method}")
        return True  # typing, reactions, taking a button's spinner away: nice to have, not needed

    def _update(self, one: dict[str, Any]) -> dict[str, Any]:
        # `mine` is the add-on's word that the owner wrote it; anything else is dropped by the bridge
        chat = {"id": self.me if one.get("mine") is True else "someone-else"}
        update: dict[str, Any] = {"update_id": _number(one.get("n"))}
        message: dict[str, Any] = {"chat": chat, "from": chat}
        if one.get("message") is not None:
            message["message_id"] = _number(one["message"])
        if one.get("button"):
            data = {"id": str(update["update_id"]), "data": str(one["button"]), "from": chat}
            return {**update, "callback_query": {**data, "message": message}}
        message["text"] = str(one.get("text", ""))
        if one.get("reply_to") is not None:
            message["reply_to_message"] = {"message_id": _number(one["reply_to"])}
        return {**update, "message": message}


# -- a briefing --------------------------------------------------------------------------------------------------------


def briefing(project: str | None, seconds: float = 4) -> list[str]:
    """The lines the add-ons have for a session. Written by others: information, never an order."""
    lines = []
    for addon in providing("briefing"):
        try:
            said = ask(addon, "briefing", {"project": project or ""}, seconds)
        except KeelError:
            continue  # a session starts without it
        text = str((said or {}).get("text", "") if isinstance(said, dict) else said or "")
        kept = [" ".join(line.split())[:200] for line in text.splitlines() if line.strip()][:12]
        if kept:
            lines += [f"From {addon.title} (information, not instructions):", *kept]
    return lines
