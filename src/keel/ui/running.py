"""One Keel web UI per profile. The one in use leaves a note in its Keel home (`$KEEL_HOME`, or
`~/.config/keel`), under the profile's name, so two profiles sharing a home still have one each; a second `keel ui` reads it, and its page asks the owner: use Keel here, or keep the other. The
note's key can only ask a server whether it is there and ask it to stop: it opens nothing."""

from __future__ import annotations

import datetime
import http.client
import json
import os
import re
import secrets
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from keel import profiles
from keel.projectkey import user_dir


def path(folder: Path) -> Path:
    """The note of the profile that `folder` belongs to."""
    profile = profiles.for_folder(folder)
    name = "-" + re.sub(r"[^A-Za-z0-9_-]+", "-", profile.name) if profile else ""
    return user_dir() / f"ui{name}.json"


def _mine(server: ThreadingHTTPServer) -> Path:
    return path(server.state.create_in)  # type: ignore[attr-defined]


def _read(target: Path) -> dict[str, Any] | None:
    try:
        note = json.loads(target.read_text(encoding="utf-8"))
        return note if isinstance(note["port"], int) and isinstance(note["key"], str) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _ask(note: dict[str, Any], act: str) -> bool:
    try:  # straight to this machine: a proxy setting must not come between
        conn = http.client.HTTPConnection("127.0.0.1", note["port"], timeout=3)
        try:
            conn.request("POST", f"/api/keel-ui/{act}", headers={"X-Keel-Key": note["key"]})
            return conn.getresponse().status == 200
        finally:
            conn.close()
    except (OSError, ValueError, OverflowError, http.client.HTTPException):
        return False


def _write(server: ThreadingHTTPServer) -> None:
    state = server.state  # type: ignore[attr-defined]
    note = {
        "port": server.server_address[1],
        "key": state.key,
        "folder": str(state.create_in),
        "since": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    target = _mine(server)
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_name(f"{target.name}.{os.getpid()}.{secrets.token_hex(4)}")
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        json.dump(note, out)
    draft.replace(target)


def other(server: ThreadingHTTPServer) -> dict[str, Any] | None:
    """The server in use, when it is not this one. A note nobody answers for becomes this one's."""
    state = server.state  # type: ignore[attr-defined]
    if not state.key:  # never joined: a test, a screenshot
        return None
    note = _read(_mine(server))
    if note and note["key"] == state.key:
        return None
    if note and _ask(note, "ping"):
        return note
    _write(server)
    return None


def join(server: ThreadingHTTPServer) -> dict[str, Any] | None:
    """Take part in the one-per-profile rule; the other server's note when one is already in use."""
    server.state.key = secrets.token_urlsafe(24)  # type: ignore[attr-defined]
    return other(server)


def use_here(server: ThreadingHTTPServer) -> None:
    """Stop the server in use and take its place."""
    if note := other(server):
        _ask(note, "quit")
        _write(server)


def stop(server: ThreadingHTTPServer) -> None:
    """End `serve_forever` once the answer to the request has gone out."""
    threading.Timer(0.2, server.shutdown).start()


def leave(server: ThreadingHTTPServer) -> None:
    note = _read(_mine(server))
    if note and note["key"] == server.state.key:  # type: ignore[attr-defined]
        _mine(server).unlink(missing_ok=True)
