"""Smriti for Keel: your memory above any one project, as at most 12 short lines in a session's briefing.

It only reads Smriti's brief. Saving and searching go through Smriti's own API or MCP server. The address and the key
come from the add-on's settings, or from `~/.smriti.env` as before. The key goes to that address only."""

from __future__ import annotations

import json
import os
import shlex
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LINES, WIDTH = 12, 200
NAMES = ("SMRITI", "SMRITI_KEY")
KINDS = (("preferences", "Preference"), ("goals", "Goal"), ("todos", "To-do"), ("notes", "Note"),
         ("projects", "Project"))  # fmt: skip


class Refused(Exception):
    pass


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None  # the key is for this address only


def settings():
    values = {name: os.environ.get(name, "") for name in NAMES}
    if not all(values.values()):
        try:
            lines = (Path.home() / ".smriti.env").read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError, RuntimeError):
            lines = []
        for line in lines:
            name, found, value = line.strip().removeprefix("export ").partition("=")
            if found and name in values and not values[name]:
                try:
                    values[name] = "".join(shlex.split(value, comments=True))
                except ValueError:
                    continue
    address = values["SMRITI"].rstrip("/").removesuffix("/mcp")  # the brief sits beside MCP
    if not address or not values["SMRITI_KEY"]:
        raise Refused("set SMRITI and SMRITI_KEY first")
    return address, values["SMRITI_KEY"]


def brief(project):
    address, key = settings()
    parts = urllib.parse.urlsplit(address)
    local = parts.hostname in {"127.0.0.1", "localhost", "::1"}
    if not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise Refused("the address must be https, so the key is not sent in the open")
    query = "?" + urllib.parse.urlencode({"project": project}) if project else ""
    handlers = [Stay] + ([urllib.request.ProxyHandler({})] if local else [])
    try:
        asked = urllib.request.Request(f"{address}/brief{query}", headers={"X-API-Key": key})
        # Keel waits 4 seconds for a briefing
        with urllib.request.build_opener(*handlers).open(asked, timeout=3) as answer:
            data = json.loads(answer.read(200_000))["data"]
    except urllib.error.HTTPError as error:
        if error.code == 429:
            raise Refused("it says too many requests: try again later") from None
        raise Refused(f"it refused (HTTP {error.code}): check the address and the key") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused("it could not be read (server off, or not a Smriti address)") from None
    if not isinstance(data, dict):
        raise Refused("it gave an answer this add-on does not know")
    return data


def flat(value):
    return " ".join(str("" if value is None else value).split())


def line(key, title, entry):
    text = flat(entry.get("text") or entry.get("summary"))
    if key == "projects":
        start, about = f"{title} {flat(entry.get('name'))}: ", ""
    else:
        when = str(entry.get("created_at") or "")[:10]  # old notes are not current truth
        guess = "a guess" if entry.get("basis") == "guessed" else ""
        known = [flat(entry.get("by")), when, guess, f"id {flat(entry.get('id'))}"]
        start, about = f"{title}: ", " [" + ", ".join(x for x in known if x)[:60] + "]"
    room = WIDTH - len(start) - len(about)
    return start + (text if len(text) <= room else text[: room - 1] + "…") + about


def entries(data, key):
    return [e for e in data.get(key) or [] if isinstance(e, dict)]


def shorten(data):
    """Every kind gets a line before any kind gets a second; what did not fit is counted."""
    foot = []
    if advice := [flat(a) for a in data.get("save_when") or []]:
        foot.append(("When to save: " + " ".join(advice))[:WIDTH])
    if waiting := data.get("waiting_for_owner"):
        foot.append(f"Waiting for the owner's yes: {flat(waiting)}"[:WIDTH])
    waiting_lines = [[line(key, title, e) for e in entries(data, key)] for key, title in KINDS]
    total = sum(len(kind) for kind in waiting_lines)
    room = LINES - len(foot)
    if total > room:
        room -= 1  # for the count of the rest
    kept = [0] * len(KINDS)
    while sum(kept) < min(room, total):
        for index, kind in enumerate(waiting_lines):
            if kept[index] < len(kind) and sum(kept) < room:
                kept[index] += 1
    found = [text for index, kind in enumerate(waiting_lines) for text in kind[: kept[index]]]
    if total > len(found):
        found.append(f"({total - len(found)} more in Smriti)")
    return "\n".join(found + foot) if found else ""


def briefing(args):
    try:
        return {"text": shorten(brief(args.get("project") or ""))}
    except Refused as error:
        return {"text": f"Smriti: {error}."}  # said, so an empty memory is not mistaken for none


def check(_args):
    data = brief("")
    count = sum(len(entries(data, key)) for key, _ in KINDS)
    return f"Smriti answered: {count} {'entry' if count == 1 else 'entries'}."


CALLS = {"check": check, "briefing": briefing}


def main():
    try:
        asked = json.load(sys.stdin)
        call = str(asked.get("call"))
        if call not in CALLS:
            raise Refused(f"it does not know the call {call}")
        answer = {"ok": True, "result": CALLS[call](asked.get("args") or {})}
    except Refused as error:
        answer = {"ok": False, "error": str(error)}
    except (ValueError, KeyError, TypeError, AttributeError):
        answer = {"ok": False, "error": "the question or Smriti's answer was not as expected"}
    json.dump(answer, sys.stdout)


if __name__ == "__main__":
    main()
