"""Discord for Keel: one question on standard input, one answer on standard output, over Discord's REST API.

Discord sends a button press only over its gateway or to a public web address, and this program has neither (it runs
for one question and ends). So choices are numbered in the text and answered by replying with a number. What the
numbers stand for is kept in the last line of the bot's own message, so nothing is stored on this computer."""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = (os.environ.get("DISCORD_API") or "https://discord.com/api/v10").rstrip("/")
AGENT = "DiscordBot (https://github.com/Eganathan/keel, 1)"  # Discord asks for this shape
LIMIT = 2000  # characters of one message
MESSAGES = 4  # at most this many for one long text
MARK = "-# keys "  # "-#" is Discord's small print
CUT = "\n… (cut)"
EPOCH = 1420070400000  # where Discord's ids start counting, in milliseconds
CONTENT_INTENT = 1 << 18 | 1 << 19
WAIT, EVERY = 20.0, 2.0  # seconds: the longest a poll waits, and how often it looks
PAGES = 5  # of 100 messages
FRESH = 10.0  # seconds


class Refused(Exception):
    def __init__(self, why, code=0):
        super().__init__(why)
        self.code = code


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None  # the token is for this address only


def setting(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise Refused(f"set {name} first")
    return value


def ident(name):
    value = setting(name)
    if not value.isdigit():
        raise Refused(f"{name} is an id, a long number: turn on Developer Mode and copy it")
    return value


def request(method, path, body=None):
    parts = urllib.parse.urlsplit(API)
    local = parts.hostname in {"127.0.0.1", "localhost", "::1"}
    if not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise Refused("the address must be https")
    headers = {"Authorization": f"Bot {setting('DISCORD_TOKEN')}", "User-Agent": AGENT,
               "Content-Type": "application/json"}  # fmt: skip
    data = json.dumps(body).encode() if body is not None else None
    asked = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    handlers = [Stay] + ([urllib.request.ProxyHandler({})] if local else [])
    try:
        with urllib.request.build_opener(*handlers).open(asked, timeout=8) as answer:
            return json.loads(answer.read(4_000_000) or b"null")
    except urllib.error.HTTPError as error:
        raise refusal(error) from None
    except (OSError, ValueError):
        raise Refused("Discord could not be reached") from None


def refusal(error):
    try:
        said = json.loads(error.read(2000))
    except (OSError, ValueError):
        said = {}
    said = said if isinstance(said, dict) else {}
    code = error.code
    if code == 429:
        wait = said.get("retry_after") or error.headers.get("Retry-After") or 1
        return Refused(
            f"Discord says too many requests: wait {math.ceil(float(wait))} seconds", code
        )
    if code == 401:
        return Refused("Discord did not take the token: check DISCORD_TOKEN", code)
    if code == 403:
        return Refused(
            "the bot is not allowed to do that in this channel (see its permissions)", code
        )
    if code == 404:
        return Refused("Discord has no such channel or message: check DISCORD_CHANNEL", code)
    return Refused(
        f"Discord refused: {str(said.get('message') or 'no reason given')[:120]} (HTTP {code})",
        code,
    )


def messages_path():
    return f"/channels/{ident('DISCORD_CHANNEL')}/messages"


# -- writing ----------------------------------------------------------------------------------------------------------


def footer(buttons):
    """The numbered choices under a message, and in its last line what each number stands for."""
    flat = [b for row in buttons or [] for b in row if b.get("data")]
    if not flat:
        return ""
    lines = [f"{n}. {' '.join(str(b.get('text', '')).split())[:80]}" for n, b in enumerate(flat, 1)]
    keys = json.dumps([str(b["data"]) for b in flat], separators=(",", ":"), ensure_ascii=False)
    found = "\n\n" + "\n".join([*lines, "Reply to this message with a number.", MARK + keys])
    if len(found) > LIMIT // 2:
        raise Refused("too many choices for one Discord message")
    return found


def plain(text):
    # only the add-on writes the line that names the choices: words from elsewhere cannot pose as it
    return re.sub(r"(?m)^-# keys ", "keys ", str(text or "")).strip()


def pieces(text, last):
    """The text as messages of at most LIMIT characters; the last one leaves room for `last` characters."""
    found = []
    while len(text) + last > LIMIT and len(found) < MESSAGES - 1:
        size = min(LIMIT, len(text))
        cut = text.rfind("\n", 0, size)
        cut = cut if cut > size // 2 else size
        found.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if len(text) + last > LIMIT:
        text = text[: LIMIT - last - len(CUT)] + CUT
    return [*found, text]


def body(content):
    return {
        "content": content,
        "allowed_mentions": {"parse": []},
    }  # no @everyone from an agent's words


def send(args):
    path, foot = messages_path(), footer(args.get("buttons"))
    *earlier, last = pieces(plain(args.get("text")), len(foot))
    for part in earlier:
        if part.strip():
            request("POST", path, body(part))
    # the choices go last, and theirs is the id Keel remembers
    sent = request("POST", path, body((last + foot).strip() or "…"))
    return {"id": int(sent["id"])}


def edit(args):
    path, foot = f"{messages_path()}/{int(args['id'])}", footer(args.get("buttons"))
    text = plain(args.get("text"))
    if len(text) + len(foot) > LIMIT:
        text = text[: LIMIT - len(foot) - len(CUT)] + CUT
    request("PATCH", path, body((text + foot).strip() or "…"))
    return True


# -- reading ----------------------------------------------------------------------------------------------------------


def since(after):
    """Messages with an id of `after` or more, oldest first. Asked by REST: there is no connection to keep."""
    path, found, last = messages_path(), [], after - 1
    for _ in range(PAGES):
        page = request("GET", f"{path}?after={last}&limit=100") or []
        found += page
        if len(page) < 100:
            break
        last = max(int(m["id"]) for m in page)
    return sorted(found, key=lambda m: int(m["id"]))


def is_owner(message, owner):
    author = message.get("author") or {}
    return author.get("id") == owner and not author.get("bot") and not message.get("webhook_id")


def choice(reply, replied_id):
    """The button a number stands for: read from the message replied to, which must be this bot's own and
    unchanged since the number was written."""
    number = re.fullmatch(r"\s*(\d{1,2})\s*[.)]?\s*", reply.get("content") or "")
    if not number:
        return None
    if "referenced_message" in reply:
        original = reply["referenced_message"]
    else:
        try:
            original = request("GET", f"{messages_path()}/{replied_id}")
        except Refused as error:
            if error.code != 404:
                raise
            return None
    if not original:
        return None
    last = str(original.get("content") or "").rsplit("\n", 1)[-1]
    if not last.startswith(MARK):
        return None
    if str(original.get("edited_timestamp") or "") > str(reply.get("timestamp") or ""):
        return None  # other choices may stand there now
    if (original.get("author") or {}).get("id") != request("GET", "/users/@me")["id"]:
        return None
    try:
        keys = json.loads(last[len(MARK) :])
        at = int(number.group(1))
        return str(keys[at - 1]) if at >= 1 else None
    except (ValueError, IndexError, TypeError, KeyError):
        return None


def update(message, owner):
    number = int(message["id"])
    if not is_owner(message, owner):
        # its place only, so Keel can move past it: nobody else's words go any further
        return {"n": number, "message": number, "text": "", "mine": False}
    found = {"n": number, "message": number, "text": message.get("content") or "", "mine": True}
    replied = (message.get("message_reference") or {}).get("message_id")
    if message.get("type") == 19 and replied:
        data = choice(message, int(replied))
        if data:
            return {**found, "message": int(replied), "text": "", "button": data}
        found["reply_to"] = int(replied)
    return found


def poll(args):
    owner = ident("DISCORD_USER")
    after = int(args.get("after") or 0)
    if after <= 0:
        # nothing old: only the place to read on from, one past the newest message there is
        latest = request("GET", f"{messages_path()}?limit=1")
        newest = int(latest[0]["id"]) if latest else (int(time.time() * 1000) - EPOCH) << 22
        return [{"n": newest + 1, "text": "", "mine": False}]
    until = time.monotonic() + min(max(float(args.get("wait") or 0), 0), WAIT)
    # Keel asks again for messages it has not taken yet, so only a fresh one ends the wait early
    fresh = (int((time.time() - FRESH) * 1000) - EPOCH) << 22
    while True:
        found = since(after)
        left = until - time.monotonic()
        if left <= 0 or any(int(m["id"]) > fresh and is_owner(m, owner) for m in found):
            return [update(m, owner) for m in found]
        time.sleep(min(EVERY, left))


def check(_args):
    owner = ident("DISCORD_USER")
    me = request("GET", "/users/@me")
    if me["id"] == owner:
        raise Refused("DISCORD_USER is the bot's own id: put yours there")
    channel = request("GET", f"/channels/{ident('DISCORD_CHANNEL')}")
    request("GET", f"{messages_path()}?limit=1")
    if channel.get("type") != 1:  # a direct message with the bot shows its words without the intent
        flags = request("GET", "/applications/@me").get("flags")
        if flags is not None and not flags & CONTENT_INTENT:
            raise Refused("turn on Message Content Intent (Developer Portal, your app, Bot), "
                          "or Discord gives the bot your replies with no words")  # fmt: skip
    where = f"#{channel['name']}" if channel.get("name") else "a direct message"
    return f"Connected as {me.get('username')}, writing to {where}."


def delete(args):
    request("DELETE", f"{messages_path()}/{ident(args['id'])}")


CALLS = {
    "check": check,
    "chat.send": send,
    "chat.edit": edit,
    "chat.delete": delete,
    "chat.poll": poll,
}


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
        answer = {"ok": False, "error": "the question or Discord's answer was not as expected"}
    json.dump(answer, sys.stdout)


if __name__ == "__main__":
    main()
