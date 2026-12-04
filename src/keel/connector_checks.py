"""Checks a person can run on a connector before trusting it, and what the page remembers about them.

- Telegram: who the bot is (`getMe`), and which chats have written to it (`getUpdates`), so a chat id is picked
  from a list instead of being looked up by hand.
- Email: connect, upgrade to TLS and log in, without sending anything.
- Cliq: the shape of the webhook address. Cliq has no "verify without sending" call, so the real proof is a test
  message (see `keel.connectors.send_cliq`).

Every failure is turned into plain words. A message never holds a token, an address or a password. These calls reach
the network, so only a person's action (the page, the command line) runs them; no agent tool does.
"""

from __future__ import annotations

import datetime
import json
import smtplib
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from keel.connectors import TIMEOUT, SendError, _check_url, _is_loopback, tls_context
from keel.errors import KeelError
from keel.store import _write_json

CHECKS = Path("local") / "connector-checks.json"
UPDATE_KINDS = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
    "my_chat_member",
    "chat_member",
)


def _telegram_problem(code: int) -> str:
    if code in {401, 404}:
        return "Telegram rejected the token: copy the whole token from BotFather again"
    if code == 409:
        return (
            "a webhook is set on this bot, so its chats cannot be listed; remove the webhook, "
            "or enter the chat id by hand"
        )
    if code == 429:
        return "Telegram asked to slow down; try again in a minute"
    return f"Telegram refused the request (code {code})"


def _telegram(connector: dict[str, Any], token: str, method: str, payload: dict[str, Any]) -> Any:
    base = str(connector.get("api_base", "https://api.telegram.org")).rstrip("/")
    url = f"{base}/bot{token}/{method}"
    _check_url(url)
    request = urllib.request.Request(  # noqa: S310 - the scheme was checked above
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=tls_context()) as response:  # noqa: S310
            document = json.loads(response.read(1_000_000) or b"{}")
    except urllib.error.HTTPError as error:
        raise SendError(_telegram_problem(error.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise SendError(
            "Telegram could not be reached from this machine (check the network, a proxy or a certificate)"
        ) from None
    if not document.get("ok"):
        raise SendError(_telegram_problem(int(document.get("error_code", 0))))
    return document.get("result")


def telegram_bot(connector: dict[str, Any], token: str) -> dict[str, Any]:
    """Who the bot is. Proves the token is valid."""
    bot = _telegram(connector, token, "getMe", {}) or {}
    return {
        "id": bot.get("id"),
        "name": bot.get("first_name", ""),
        "username": bot.get("username", ""),
        "can_join_groups": bool(bot.get("can_join_groups", False)),
        "reads_all_group_messages": bool(bot.get("can_read_all_group_messages", False)),
    }


def _chat_title(chat: dict[str, Any]) -> str:
    name = " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p)
    return str(
        chat.get("title")
        or name
        or (f"@{chat['username']}" if chat.get("username") else chat.get("id"))
    )


def telegram_chats(connector: dict[str, Any], token: str) -> list[dict[str, Any]]:
    """The chats that have written to the bot recently, once each, newest first. Reading updates never confirms
    them, so nothing is consumed (Telegram keeps them for 24 hours)."""
    updates = (
        _telegram(
            connector,
            token,
            "getUpdates",
            {"limit": 100, "timeout": 0, "allowed_updates": list(UPDATE_KINDS)},
        )
        or []
    )
    seen: dict[str, dict[str, Any]] = {}
    for update in updates:
        for kind in UPDATE_KINDS:
            event = update.get(kind)
            if not isinstance(event, dict) or not isinstance(event.get("chat"), dict):
                continue
            chat, when = event["chat"], int(event.get("date", 0))
            key = str(chat["id"])
            entry = seen.setdefault(
                key,
                {
                    "id": key,
                    "type": chat.get("type", ""),
                    "title": _chat_title(chat),
                    "username": chat.get("username"),
                    "_when": when,
                },
            )
            entry["_when"] = max(entry["_when"], when)
            entry["username"] = entry["username"] or chat.get("username")
    ordered = sorted(seen.values(), key=lambda c: c["_when"], reverse=True)
    return [{k: v for k, v in c.items() if k != "_when"} for c in ordered]


def check_smtp(connector: dict[str, Any], password: str | None) -> None:
    """Connect, upgrade to TLS and log in, without sending. Raises SendError in plain words."""
    host = str(connector["host"])
    security = connector.get("security", "starttls")
    if security == "none" and not _is_loopback(host):
        raise SendError("plain SMTP is only allowed to this machine; use starttls or ssl")
    port = int(connector.get("port", 465 if security == "ssl" else 587))
    try:
        if security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                host, port, timeout=TIMEOUT, context=tls_context()
            )
        else:
            server = smtplib.SMTP(host, port, timeout=TIMEOUT)
        with server:
            if security == "starttls":
                server.starttls(context=tls_context())
            if connector.get("username"):
                server.login(str(connector["username"]), password or "")
            server.noop()
    except smtplib.SMTPAuthenticationError:
        raise SendError("the mail server rejected the login") from None
    except smtplib.SMTPResponseException as error:
        raise SendError(f"the mail server answered with code {error.smtp_code}") from None
    except (smtplib.SMTPException, OSError, TimeoutError, ssl.SSLError):
        raise SendError("the mail server could not be reached, or the connection failed") from None


def check_cliq(webhook: str) -> dict[str, Any]:
    """Whether a Cliq webhook address is shaped right. It cannot be proven without sending a message."""
    parsed = urlparse(webhook)
    if parsed.scheme != "https":
        return {
            "ok": False,
            "notes": ["the address must be https, so the key in it is not sent in the clear"],
        }
    if not parsed.hostname:
        return {"ok": False, "notes": ["that is not a web address"]}
    notes = []
    if "zapikey" not in parse_qs(parsed.query):
        notes.append("the address has no key (zapikey), so Cliq will probably refuse it")
    return {"ok": True, "notes": notes}


def run_check(connector: dict[str, Any], get_secret: Callable[[], str | None]) -> dict[str, Any]:
    """Run the check that fits the connector's kind. One place, used by the web page and the command line. A
    failure (a refusal, a missing secret) is a normal answer in plain words: `{"ok": False, "problem": ...}`."""
    kind = connector["kind"]
    try:
        secret = get_secret()
        if kind == "telegram":
            bot = telegram_bot(connector, secret or "")
            note = f"bot @{bot['username']}" if bot["username"] else "bot found"
            return {"ok": True, "kind": kind, "bot": bot, "note": note}
        if kind == "email":
            check_smtp(connector, secret)
            logged = " and logged in" if connector.get("username") else ""
            return {"ok": True, "kind": kind, "note": f"connected{logged}; nothing was sent"}
        verdict = check_cliq(secret or "")
        note = (
            "; ".join(verdict["notes"]) or "the address looks right; send a test message to be sure"
        )
        return {"ok": verdict["ok"], "kind": kind, "notes": verdict["notes"], "note": note}
    except KeelError as error:
        return {"ok": False, "kind": kind, "problem": str(error), "note": str(error)}


# -- what the page remembers: the outcome in words, never an address, a token or a value ----------------------


def last_checks(root: Path) -> dict[str, dict[str, Any]]:
    try:
        document = json.loads((root / CHECKS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def record(root: Path, name: str, *, ok: bool, note: str) -> None:
    seen = last_checks(root)
    seen[name] = {
        "time": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "ok": ok,
        "note": note[:200],
    }
    _write_json(root / CHECKS, seen)
