"""The same page on the owner's phone. Keel still listens on this computer only: a private network (Tailscale) or a
tunnel of the owner's own brings an https address to it, and only a phone that was added gets in.

A phone is added with a code that works once, for five minutes. It then holds a key of its own, kept here as a hash,
which can be taken back. It sees the work and deals with it (jobs, chat, todos, issues); what opens this computer
further (allowing commands, add-ons, secrets, settings, shipping, merging) is done at the computer."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import html
import json
import platform
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from keel.connectors import open_url
from keel.errors import KeelError, ValidationError
from keel.projectkey import user_dir

COOKIE = "__Host-keelphone"  # the browser keeps such a cookie to this one https host
DAYS = 90
CODE_SECONDS = 300
HELLO = "keel-phone"  # what /pair answers with, so the address can be checked
_lock = threading.Lock()
_code: dict[str, Any] = {}  # the one open invitation: {"hash", "until"}

GET = {
    "/api/state", "/api/setup/checklist", "/api/counts", "/api/projects", "/api/pins", "/api/doc", "/api/help", "/api/server",
    "/api/crew", "/api/crew/task", "/api/crew/counts", "/api/crew/shot", "/api/crew/roles", "/api/crew/skills",
    "/api/crew/page", "/api/goals", "/api/chat", "/api/issues", "/api/issues/thread", "/api/pulls", "/api/improve",
    "/api/improve/working", "/api/reports", "/api/modes", "/api/modes/one", "/api/unattended",
}  # fmt: skip
POST = {
    "/api/call", "/api/render", "/api/crew/new", "/api/crew/say", "/api/crew/approve", "/api/crew/permit",
    "/api/crew/accept", "/api/crew/rate", "/api/crew/run", "/api/crew/stop", "/api/crew/pause", "/api/crew/halt",
    "/api/crew/discard", "/api/goals", "/api/chat/send", "/api/chat/stop", "/api/issues/refresh", "/api/issues/comment",
    "/api/pulls/refresh", "/api/pulls/review", "/api/improve/act", "/api/unattended/off",
}  # fmt: skip
TOOLS = {
    "add_item",
    "update_item",
    "move_item",
    "add_note",
    "start_item",
    "finish_item",
}  # and all that only read


def _path() -> Path:
    return user_dir() / "phone.json"


def _load() -> dict[str, Any]:
    try:
        found = json.loads(_path().read_text(encoding="utf-8"))
        return {"address": str(found["address"]), "devices": list(found["devices"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {"address": "", "devices": []}


def _save(document: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.tmp")
    draft.touch(mode=0o600)
    draft.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    draft.replace(path)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _now() -> datetime.datetime:
    return datetime.datetime.now().astimezone()


# -- asked by the server, at every request ----------------------------------------------------------------------------


def is_phone(host: str) -> bool:
    """Whether a request came by the phone's address. Anything else but this computer's own is refused."""
    address = _load()["address"]
    return bool(address) and host.lower() == urlsplit(address).netloc.lower()


def known(cookies: str) -> bool:
    """Whether the request carries the key of a phone that was added and not taken away."""
    for part in cookies.split(";"):
        name, _, value = part.strip().partition("=")
        if name != COOKIE:
            continue
        device, _, secret = value.partition(".")
        with _lock:
            document = _load()
            for one in document["devices"]:
                if one["id"] != device or not hmac.compare_digest(one["hash"], _hash(secret)):
                    continue
                added = datetime.datetime.fromisoformat(one["added"])
                if _now() - added > datetime.timedelta(days=DAYS):
                    return False
                if one.get("seen", "")[:13] != _now().isoformat()[:13]:  # once an hour is enough
                    one["seen"] = _now().isoformat(timespec="seconds")
                    _save(document)
                return True
    return False


def refused(method: str, path: str, body: dict[str, Any] | None = None, reads: bool = False) -> str:
    """Why a phone may not do this, or ""."""
    fine = path in (GET if method == "GET" else POST) or path.startswith("/api/help/")
    if fine and body is not None:
        if path == "/api/call":
            fine = reads or body.get("tool") in TOOLS
        elif path == "/api/improve/act":
            fine = not str(body.get("act")).startswith("eval")
        elif path == "/api/crew/permit":
            fine = body.get("everything") is not True
    return "" if fine else "This is done at the computer, not from a phone."


# -- adding a phone ---------------------------------------------------------------------------------------------------


def invite() -> str:
    """The link that adds one phone, once."""
    address = _load()["address"]
    if not address:
        raise ValidationError("say first at which address the phone reaches this computer")
    code = secrets.token_urlsafe(16)
    with _lock:
        _code.update(hash=_hash(code), until=time.monotonic() + CODE_SECONDS)
    return f"{address}/pair?c={code}"


def _open(code: str) -> bool:
    return (
        bool(_code)
        and time.monotonic() < _code["until"]
        and hmac.compare_digest(_code["hash"], _hash(code))
    )


def page(code: str) -> str:
    """What the link shows. Only the button uses the code up, so a preview of the link does not."""
    said = (
        f'<p>This phone will see your projects and can answer and start jobs.</p><form method="post" action="/pair">'
        f'<input type="hidden" name="c" value="{html.escape(code)}"><label>Its name '
        '<input name="name" value="My phone" maxlength="40"></label><button>Add this phone</button></form>'
        if _open(code)
        else "<p>This phone is not added, or the link was used or is too old. On the computer, open Keel, Settings, "
        "Phone, and press <b>Add a phone</b>.</p>"
    )
    return (
        (
            '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta name="generator" content="{HELLO}"><title>Keel</title><style>body{{font:16px/1.6 system-ui;'
            "max-width:420px;margin:14vh auto;padding:0 20px;color:#e6edf5;background:#0b0f14}input,button{font:inherit;"
            "width:100%;box-sizing:border-box;padding:12px;margin:8px 0;border-radius:10px;border:1px solid #2a3645;"
            "background:#121922;color:inherit}button{background:#2dd4bf;color:#04110f;font-weight:600}</style>"
            f"<h1>Keel</h1>{said}"
        )
        .replace("{{", "{")
        .replace("}}", "}")
    )


def add(code: str, name: str) -> str | None:
    """The cookie of a phone added with this code, or None."""
    with _lock:
        if not _open(code):
            return None
        _code.clear()
        device, secret = secrets.token_hex(4), secrets.token_urlsafe(32)
        document = _load()
        document["devices"].append(
            {
                "id": device,
                "name": " ".join(name.split())[:40] or "Phone",
                "hash": _hash(secret),
                "added": _now().isoformat(timespec="seconds"),
                "seen": "",
            }
        )
        _save(document)
    return (
        f"{COOKIE}={device}.{secret}; HttpOnly; Secure; SameSite=Strict; Path=/; "
        f"Max-Age={DAYS * 86400}"
    )


# -- the Settings page, at the computer -------------------------------------------------------------------------------


def set_address(text: str) -> None:
    text = text.strip().rstrip("/")
    if text:
        parts = urlsplit(text)
        plain = parts.netloc and not (parts.path or parts.query or parts.fragment or parts.username)
        if (
            parts.scheme != "https"
            or not plain
            or not re.fullmatch(r"[A-Za-z0-9.:-]+", parts.netloc)
        ):
            raise ValidationError("the address looks like https://my-mac.example.ts.net")
        text = f"https://{parts.netloc.lower()}"
    with _lock:
        _save({**_load(), "address": text})


def check() -> str:
    """Whether this very Keel answers at the address."""
    address = _load()["address"]
    if not address:
        return "Say first at which address the phone reaches this computer."
    try:
        with open_url(urllib.request.Request(f"{address}/pair"), 8) as answer:  # noqa: S310 - https only
            found = HELLO in answer.read(20_000).decode("utf-8", "replace")
    except (OSError, ValueError, KeelError):
        return f"Nothing answers at {address} from this computer."
    return "" if found else f"Something else than Keel answers at {address}."


def _tailscale() -> str:
    """The program on this computer, wherever it was installed from."""
    app = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    return shutil.which("tailscale") or (str(app) if app.exists() else "")


def _ask(*line: str) -> dict[str, Any]:
    try:
        done = subprocess.run(line, capture_output=True, text=True, timeout=4)
        found = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return found if isinstance(found, dict) else {}


def way(port: int) -> dict[str, Any]:
    """How far the private way to this computer is: `step` is what comes next, `address` where it is ready."""
    system = {"Darwin": "mac", "Linux": "linux"}.get(platform.system(), "")
    here = {"step": "install", "system": system, "brew": bool(shutil.which("brew")), "address": ""}
    if not (program := _tailscale()):
        return here
    now = _ask(program, "status", "--json")
    if not now:
        return {**here, "step": "start"}
    if now.get("BackendState") != "Running":
        return {**here, "step": "sign-in"}
    served = _ask(program, "serve", "status", "--json")
    for host, site in (served.get("Web") or {}).items():
        handler = ((site or {}).get("Handlers") or {}).get("/") or {}
        if re.fullmatch(rf"https?://(127\.0\.0\.1|localhost):{port}/?", str(handler.get("Proxy"))):
            return {**here, "step": "ready", "address": f"https://{host.removesuffix(':443')}"}
    return {**here, "step": "serve"}


def view(port: int) -> dict[str, Any]:
    document = _load()
    return {
        "address": document["address"],
        "devices": [
            {k: d.get(k, "") for k in ("id", "name", "added", "seen")} for d in document["devices"]
        ],
        "port": port,
        "way": way(port),
    }


def act(body: dict[str, Any]) -> dict[str, Any]:
    what = body.get("act")
    if what == "address":
        set_address(str(body.get("address") or ""))
    elif what == "check":
        return {"problem": check()}
    elif what == "invite":
        return {"link": invite(), "seconds": CODE_SECONDS}
    elif what == "remove":
        with _lock:
            document = _load()
            document["devices"] = [d for d in document["devices"] if d["id"] != body.get("id")]
            _save(document)
    else:
        raise ValidationError("that is not something to do here")
    return {"ok": True}
