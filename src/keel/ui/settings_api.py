"""One line about each Settings page: what is on, and what needs a look. Read from this machine only, no network."""

from __future__ import annotations

from typing import Any

from keel import actions, addons, crew, hooks, notify, secret_status
from keel.connectors import load_connectors
from keel.projectkey import user_dir
from keel.ui import remote

Query = dict[str, list[str]]


def _count(number: int, one: str, many: str = "") -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"


def _line(text: str, tone: str = "") -> dict[str, str]:
    return {"text": text, "tone": tone}


def _addons() -> dict[str, str]:
    states = [(a.title, addons.status(a)) for a in addons.installed()]
    waiting = [t for t, s in states if s not in {"on", "off"}]
    on = [t for t, s in states if s == "on"]
    if waiting:
        return _line(f"{', '.join(waiting)}: needs your yes", "warn")
    return _line(", ".join(on), "ok") if on else _line("None on")


def _phone() -> dict[str, str]:
    seen = remote.view(0)
    if seen["address"] and seen["devices"]:
        return _line(_count(len(seen["devices"]), "phone"), "ok")
    return _line("Not set up")


def _telegram() -> dict[str, str]:
    if notify.load_config(user_dir()) is None:
        return _line("Not set up")
    return _line("Paused", "warn") if notify.is_paused(user_dir()) else _line("On", "ok")


def api_settings(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    listed = actions.listing(ws.root)
    waiting = sum(r.status in {"unapproved", "changed", "invalid"} for r in listed)
    listening = sum(bool(r.action and r.action.on) and r.status == "approved" for r in listed)
    connectors = len(load_connectors(ws.root)["connectors"])
    secrets = secret_status.secrets(ws)
    missing = sum(not s["found"] for s in secrets)
    cfg = crew.load_config(ws.root)
    return {
        "addons": _addons(),
        "phone": _phone(),
        "extensions": _telegram(),
        "connectors": _line(_count(connectors, "connector"), "ok") if connectors else _line("None"),
        "controls": _line(f"{_count(waiting, 'action')} to look at", "warn")
        if waiting
        else _line(_count(len(listed), "action")),
        "hooks": _line("Paused", "warn") if hooks.paused() else _line(_count(listening, "hook")),
        "secrets": _line(f"{missing} missing", "warn")
        if missing
        else _line(_count(len(secrets), "secret") if secrets else "None needed"),
        "crew": _line(f"At most {_count(cfg.max_parallel, 'project')} at once"),
    }


GET = {"/api/settings": api_settings}
