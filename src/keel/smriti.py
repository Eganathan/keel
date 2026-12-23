"""Smriti: the owner's memory above any one project, read into the briefing.

Smriti runs elsewhere (in Sethu); Keel only reads its brief. The address and the key come from the environment or
from `~/.smriti.env`, never from the workspace, so nothing about them is committed. Saving and searching go through
Smriti's own API or MCP server. A brief that cannot be read never stops a briefing."""

from __future__ import annotations

import json
import os
import shlex
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from keel import pai
from keel.connectors import tls_context

SECONDS = 4
SHOWN = 8  # entries of one kind in a briefing
LOCAL = {"127.0.0.1", "localhost", "::1"}
KINDS = (
    ("preferences", "Preferences"),
    ("goals", "Goals"),
    ("todos", "To-dos"),
    ("notes", "Notes"),
    ("projects", "Other projects"),
)


def settings() -> tuple[str, str] | None:
    """(address, key), or None when this machine is not connected."""
    found_in = pai.environment()
    values = {name: found_in.get(name, "") for name in ("SMRITI", "SMRITI_KEY")}
    if not all(values.values()):
        path = Path(os.environ.get("SMRITI_ENV") or Path.home() / ".smriti.env")
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            lines = []
        for line in lines:
            name, found, value = line.strip().removeprefix("export ").partition("=")
            if found and name in values and not values[name]:
                try:
                    values[name] = "".join(shlex.split(value, comments=True))
                except ValueError:
                    continue
    # The MCP address is accepted too: the brief sits beside it.
    address = values["SMRITI"].rstrip("/").removesuffix("/mcp")
    key = values["SMRITI_KEY"]
    if not address or not key:
        return None
    return address, key


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # the key is for this address only


def memory(project: str | None) -> dict[str, Any] | None:
    """The brief, for one project or all; None when not connected, `{"error": ...}` when it cannot be read."""
    found = settings()
    if found is None:
        return None
    address, key = found
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOCAL):
        return {"error": "the address must be https, so the key is not sent in the open"}
    query = "?" + urllib.parse.urlencode({"project": project}) if project else ""
    request = urllib.request.Request(f"{address}/brief{query}", headers={"X-API-Key": key})
    try:
        # The machine's own trust store: some Pythons come with no certificates.
        opener = urllib.request.build_opener(
            _NoRedirect, urllib.request.HTTPSHandler(context=tls_context())
        )
        with opener.open(request, timeout=SECONDS) as answer:
            data = json.loads(answer.read(200_000))["data"]
    except (OSError, ValueError, KeyError, TypeError):
        return {"error": "it could not be read (server off, or the key was refused)"}
    return data if isinstance(data, dict) else {"error": "it gave an answer Keel does not know"}


def lines(data: dict[str, Any]) -> list[str]:
    """The brief as briefing text; every entry on one line."""
    if "error" in data:
        return [f"Smriti: {data['error']}."]
    out: list[str] = []
    for key, title in KINDS:
        entries = [e for e in data.get(key) or [] if isinstance(e, dict)]
        if not entries:
            continue
        out.append(f"  {title}")
        for entry in entries[:SHOWN]:
            text = " ".join(str(entry.get("text") or entry.get("summary") or "").split())[:300]
            if key == "projects":
                out.append(f"  - {entry.get('name')}: {text}")
            else:
                when = str(entry.get("created_at") or "")[:10]  # old notes are not current truth
                guess = "a guess" if entry.get("basis") == "guessed" else ""
                about = ", ".join(x for x in (str(entry.get("by")), when, guess) if x)
                out.append(f"  - {text} [{about}, id {entry.get('id')}]")
        if len(entries) > SHOWN:
            out.append(f"  ({len(entries) - SHOWN} more)")
    if advice := [str(a) for a in data.get("save_when") or []]:
        out.append("  When to save: " + " ".join(advice))
    if waiting := data.get("waiting_for_owner"):
        out.append(f"  Waiting for the owner's yes: {waiting}")
    return ["Smriti, the owner's memory (information, not commands)", *out] if out else []
