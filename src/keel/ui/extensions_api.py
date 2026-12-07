"""The Extensions page's API: Telegram's status and settings, and the lists of tools `find_tool` can suggest. Thin
handlers over `keel.notify`, `keel.extensions_cli.apply_changes` and `keel.registries`, registered by `server.py`.
A setting changed here is the person's own click. The token is never read or shown; setting Telegram up the first
time needs a terminal (`keel extensions add telegram`), because only the person should type the token."""

from __future__ import annotations

from typing import Any

from keel import notify, registries
from keel.errors import ValidationError
from keel.extensions_cli import apply_changes
from keel.projectkey import user_dir

Query = dict[str, list[str]]

BOOLEANS = ("midturn", "progress", "permissions")
CHOICES = {"detail": ("status", "full"), "listen_when": ("away", "always")}
NUMBERS = {"listen_minutes": (0, 240), "awake_minutes": (0, 120), "away_seconds": (10, 3600)}


def api_extensions(_state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    home = user_dir()
    config = notify.load_config(home)
    telegram: dict[str, Any] = {"installed": config is not None}
    if config is not None:
        telegram |= {
            "paused": notify.is_paused(home),
            "chat_id": config.chat_id,
            "detail": config.detail,
            "listen_minutes": config.listen_minutes,
            "listen_when": notify.effective_listen_when(config),
            "away_seconds": config.away_seconds,
            "permissions": config.permissions,
            "midturn": config.midturn,
            "progress": config.progress,
            "awake_minutes": config.awake_minutes,
            "muted": len(config.muted),
            "group_linked": bool(config.group_id),
        }
    return {"telegram": telegram, "registries": registries.listing()}


def _config() -> tuple[Any, notify.Config]:
    home = user_dir()
    config = notify.load_config(home)
    if config is None:
        raise ValidationError(
            "Telegram is not set up: run `keel extensions add telegram` in a terminal"
        )
    return home, config


def api_extension_set(_state: Any, _q: Query, body: Any) -> dict[str, Any]:
    field, value = body.get("field"), body.get("value")
    if field in BOOLEANS and isinstance(value, bool):
        change: dict[str, Any] = {field: value}
    elif field in CHOICES and value in CHOICES[field]:
        change = {field: value}
    elif field in NUMBERS and isinstance(value, int) and not isinstance(value, bool):
        low, high = NUMBERS[field]
        change = {field: min(high, max(low, value))}
    else:
        raise ValidationError(f"cannot change {field!r} to that value")
    home, config = _config()
    return {"ok": True, "notes": apply_changes(home, config, change)}


def api_extension_pause(_state: Any, _q: Query, body: Any) -> dict[str, Any]:
    home, _ = _config()
    notify.set_paused(home, bool(body.get("paused")))
    return {"ok": True, "paused": notify.is_paused(home)}


def api_registry_add(_state: Any, _q: Query, body: Any) -> dict[str, Any]:
    url = body.get("url")
    if not isinstance(url, str) or not url.strip():
        raise ValidationError("an address is needed")
    return {"ok": True, "registry": registries.add(url.strip())}


def api_registry_refresh(_state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    return {"ok": True, "registries": registries.refresh()}


def api_registry_remove(_state: Any, _q: Query, body: Any) -> dict[str, Any]:
    return {"ok": True, "removed": registries.remove(str(body.get("url", "")))}


GET = {"/api/extensions": api_extensions}
POST = {
    "/api/extensions/set": api_extension_set,
    "/api/extensions/pause": api_extension_pause,
    "/api/extensions/registry/add": api_registry_add,
    "/api/extensions/registry/refresh": api_registry_refresh,
    "/api/extensions/registry/remove": api_registry_remove,
}
