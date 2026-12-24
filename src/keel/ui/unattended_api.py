"""The Unattended mode card's API (see `keel.unattended`). This is the only way the mode is turned on, and a request
here is the person's own click on the page: no tool, command or Telegram message reaches `turn_on`."""

from __future__ import annotations

import sys
import time
from typing import Any

from keel import crew, notify, unattended
from keel.errors import ValidationError
from keel.extensions_cli import allow_permission_buttons
from keel.projectkey import user_dir

Query = dict[str, list[str]]


def _crew_jobs(state: Any) -> dict[str, dict[str, str]]:
    """Jobs that are still going: working, queued, waiting for the owner or for a limit."""
    if not state.exists:
        return {}
    ws = state.workspace()
    entries = crew.load_state(ws.root)
    found = {}
    for item in crew.tasks(ws):
        entry = entries.get(item.id, {})
        if entry.get("status") == "done" or entry.get("question") in {crew.STOPPED, crew.HALTED}:
            continue
        found[f"crew:{item.id}"] = {
            "kind": "crew",
            "label": f"Crew job: {item.title}",
            "root": str(ws.root.resolve()),
            "task": item.id,
        }
    return found


def _sessions(state: Any) -> dict[str, dict[str, str]]:
    claude = {
        sid: {"kind": "claude", "label": f"Claude Code in {project} ({sid[:6]})"}
        for sid, project in unattended.claude_sessions(user_dir()).items()
    }
    return claude | _crew_jobs(state)


def api_unattended(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    home = user_dir()
    on = unattended.is_on(home)
    mode = unattended.load(home) if on else None
    chosen = mode["sessions"] if mode else {}
    now = unattended.reading()
    everything = _sessions(state) | chosen
    return {
        "linked": notify.load_config(home) is not None,
        "offered": sys.platform != "win32",
        "supported": unattended.supported(now),
        "on": on,
        "minutes_left": max(
            0, int((float(mode["since"]) + unattended.MAX_HOURS * 3600 - time.time()) / 60)
        )
        if mode
        else 0,
        "battery": now.battery,
        "charging": now.charging,
        "sessions": [
            {"id": sid, "label": entry.get("label", sid), "on": sid in chosen}
            for sid, entry in everything.items()
        ],
    }


def api_unattended_set(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    home = user_dir()
    session, on = str(body.get("id") or ""), body.get("on")
    if not isinstance(on, bool):
        raise ValidationError("on is true or false")
    if not on:
        unattended.turn_off(home, session)
        return {"ok": True}
    entry = _sessions(state).get(session)
    if entry is None:
        raise ValidationError("that session has ended")
    config = notify.load_config(home)
    if config is not None and entry["kind"] == "claude":
        allow_permission_buttons(config)
    unattended.turn_on(home, session, entry)
    unattended.start_watcher(home)
    return {"ok": True}


def api_unattended_off(_state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    unattended.end(user_dir(), "you turned it off")
    return {"ok": True}


GET = {"/api/unattended": api_unattended}
POST = {"/api/unattended/set": api_unattended_set, "/api/unattended/off": api_unattended_off}
