"""The Add-ons page's API. Adding, allowing and setting one up are the owner's acts in their own browser. A secret's
value is never asked for, kept or shown: only where it is."""

from __future__ import annotations

import shutil
import sys
from typing import Any

from keel import addons, addons_cli, notify
from keel.errors import KeelError, ValidationError
from keel.issues import _git, repo_name, split
from keel.projectkey import user_dir
from keel.projects import project_dir, project_paths
from keel.secrets import keychain_supported

Query = dict[str, list[str]]
SHOWN = 40_000  # characters of one file shown before a yes


def _how_to_save(name: str) -> str:
    """The command that keeps a secret where Keel looks by itself: typed in a terminal, hidden, never in a page."""
    if shutil.which("pai"):
        return f"pai set {name}"
    if sys.platform == "darwin":
        return f"security add-generic-password -U -s keel -a {name} -w"
    if keychain_supported():
        return f"secret-tool store --label={name} service keel account {name}"
    return ""


def _row(addon: addons.Addon) -> dict[str, Any]:
    settings = []
    for one in addon.settings:
        shown, there = addons.value_of(addon, one)
        settings.append(
            {
                "name": one.name,
                "about": one.about,
                "secret": one.secret,
                "optional": one.optional,
                "steps": one.steps,
                "link": one.link,
                "save": _how_to_save(one.name) if one.secret else "",
                "value": shown,
                "set": there,
            }
        )
    return {
        "name": addon.name,
        "title": addon.title,
        "about": addon.about,
        "provides": addon.provides,
        "hosts": addon.hosts,
        "settings": settings,
        "problem": addon.problem,
    }


def _wanted_hosts(state: Any) -> set[str]:
    """The hosts of the tracked projects, to say which add-on would be of use here."""
    if not state.exists:
        return set()
    ws = state.workspace()
    folders = [project_dir(ws), *(project_dir(ws) / p for p in project_paths(ws).values())]
    addresses = (_git(f, "remote", "get-url", "origin") for f in folders if f.is_dir())
    return {split(repo)[0] for a in addresses if (repo := repo_name(a))}


def api_addons(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    here = addons.installed()
    config = notify.load_config(user_dir())
    rows = [
        {**_row(a), "status": addons.status(a), "newer": not a.problem and addons.newer(a)}
        for a in here
    ]
    hosts, ready = _wanted_hosts(state), []
    for name, folder in addons.ready().items():
        if name not in {a.name for a in here}:
            addon = addons.read(folder)
            ready.append({**_row(addon), "useful": sorted(hosts & set(addon.hosts))})
    ready.sort(key=lambda r: (not r["useful"], r["name"]))
    return {
        "addons": rows,
        "ready": ready,
        "chat": config.chat_addon or "telegram" if config else "",
        "telegram": bool(config and config.token_ref != notify.NO_TELEGRAM),
        "folder": str(user_dir() / addons.FOLDER),
    }


def api_files(_state: Any, q: Query, _b: Any) -> dict[str, Any]:
    """Everything a yes is for, to read first, with the mark the yes must carry."""
    addon = addons.get((q.get("name") or [""])[0])
    seen, shown = addons.digest(addon.folder), []
    for path in addons.files(addon.folder):
        text = path.read_bytes()[: SHOWN + 1].decode("utf-8", errors="replace")
        cut = len(text) > SHOWN
        name = path.relative_to(addon.folder).as_posix()
        shown.append({"name": name, "text": text[:SHOWN], "cut": cut})
    return {"files": shown, "seen": seen, "run": " ".join(addon.run)}


def _text(body: Any, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{key} is needed")
    return value.strip()


def api_act(_state: Any, _q: Query, body: Any) -> dict[str, Any]:
    act = _text(body, "act")
    if act == "add":
        return {"name": addons.install(_text(body, "source")).name}
    name = _text(body, "name")
    if act == "turn-on":
        addons.turn_on(name)
    elif act == "allow":
        addons.allow(name, _text(body, "seen"))
    elif act in {"on", "off"}:
        addons.switch(name, act == "on")
    elif act == "set":
        addons.set_value(name, _text(body, "setting"), str(body.get("value") or "").strip())
    elif act == "remove":
        config = notify.load_config(user_dir())
        if config and config.chat_addon == name:
            raise ValidationError("your messages go through it: choose another way first")
        addons.remove(name)
    elif act == "use-chat":
        addons_cli.use_chat("" if name == "telegram" else name)
    else:
        raise ValidationError("that is not something to do with an add-on")
    return {"name": name}


def api_check(_state: Any, _q: Query, body: Any) -> dict[str, Any]:
    try:
        return {"ok": True, "said": addons.check(addons.get(_text(body, "name")))}
    except KeelError as error:
        return {"ok": False, "said": str(error)}


# they wait for a program or the network: the page must not wait with them
UNLOCKED = frozenset({"/api/addons/check", "/api/addons/act"})
GET = {"/api/addons": api_addons, "/api/addons/files": api_files}
POST = {"/api/addons/act": api_act, "/api/addons/check": api_check}
