"""The crew on the phone: what a job needs arrives on Telegram with buttons, and a tap or a reply acts at once.

One small record per job (`telegram/crew/crew-<task>.json`, in the owner's own Keel folder) says what was last asked:
which workspace and job, the token on its buttons, the question and the ids of its messages. A tap works once and only
for its own question; a reply counts only for the question that is open now. So an old "OK" never answers a new one.
Taps use the same `crew.approve`, `answer` and `hold` as the page; nothing here can turn Unattended mode on."""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from keel import crew, notify, unattended
from keel.connectors import split_text
from keel.errors import KeelError
from keel.store import Workspace

RECOMMENDED = "Use your recommendation."
GONE = "That is no longer open."
TOKEN = re.compile(r"^[0-9a-f]{8}$")
BUTTONS = {
    "approval": (
        (("📄 Read it", "read"), ("✅ Approve", "approve")),
        (("✏️ Send back", "back"), ("⏹ Stop job", "stop")),
    ),
    "held": (
        (("🔁 Another round", "round"), ("✅ Accept as is", "asis")),
        (("⏹ Stop job", "stop"),),
    ),
    "question": ((("👍 Use your recommendation", "rec"),), (("⏹ Stop job", "stop"),)),
    "limited": ((("⏹ Stop job", "stop"),),),
}
# when the job also asks to run commands, which the message names
PERMIT = {
    "approval": (
        (("📄 Read it", "read"), ("✅ Approve and allow", "permit")),
        (("✏️ Send back", "back"), ("⏹ Stop job", "stop")),
    ),
    "question": ((("✅ Allow and go on", "permit"),), (("⏹ Stop job", "stop"),)),
}

# the project the runner in this process works (`*`: all of them): it picks an answered job up itself
_runner: str | None = None


@contextlib.contextmanager
def running(project: str) -> Iterator[None]:
    global _runner
    before, _runner = _runner, project
    try:
        yield
    finally:
        _runner = before


def key_of(task: str) -> str:
    return f"crew-{task}"


# -- the record -------------------------------------------------------------------------------------------------------


def _file(home: Path, key: str) -> Path:
    return home / notify.STATE / "crew" / f"{key}.json"


def _save(home: Path, record: dict[str, Any]) -> None:
    notify._write(_file(home, key_of(record["task"])), json.dumps(record))


def _load(home: Path, key: str) -> dict[str, Any] | None:
    try:
        found = json.loads(_file(home, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and "task" in found else None


def _by_token(home: Path, token: str) -> dict[str, Any] | None:
    for path in (home / notify.STATE / "crew").glob("*.json"):
        found = _load(home, path.stem)
        if found and found.get("token") == token:
            return found
    return None


def _record(root: Path, task: str, kind: str, question: str) -> dict[str, Any]:
    return {
        "root": str(root.resolve()),
        "task": task,
        "kind": kind,
        "question": question,
        "token": secrets.token_hex(4),
        "at": time.time(),
        "ids": [],
        "sendback": False,
    }


def _workspace(record: dict[str, Any]) -> Workspace | None:
    try:
        ws = Workspace.open(record["root"])
        ws.get_item(crew.TODOS, record["task"])
    except KeelError:
        return None
    return ws


def _entry(ws: Workspace, task: str) -> dict[str, Any]:
    return crew.load_state(ws.root).get(task, {})


def _open(ws: Workspace, record: dict[str, Any]) -> bool:
    """Whether what was asked is still what the job waits for."""
    entry = _entry(ws, record["task"])
    wanted = {"approval": "approval", "held": "approval", "question": "waiting"}.get(record["kind"])
    return entry.get("status") == wanted and entry.get("question", "") == record["question"]


# -- sending ----------------------------------------------------------------------------------------------------------


def _keyboard(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def _send(
    config: notify.Config,
    home: Path,
    api: notify.Api,
    key: str,
    text: str,
    markup: dict[str, Any] | None = None,
) -> list[int]:
    """To the job's place, split if long, with the buttons under the last piece. Replies to any piece find the job."""
    pieces = split_text(text)
    ids = []
    for number, piece in enumerate(pieces):
        payload: dict[str, Any] = {"text": piece}
        if markup and number == len(pieces) - 1:
            payload["reply_markup"] = markup
        sent = notify._post(config, home, api, key, "sendMessage", payload)
        if isinstance(sent, dict) and "message_id" in sent:
            ids.append(int(sent["message_id"]))
    notify._remember_sent(home, ids, key)
    return ids


def tell(config: notify.Config, home: Path, ws: Workspace, task: str, text: str) -> None:
    """A job's news to the phone, with the buttons that fit where it now stands."""
    entry = _entry(ws, task)
    status = entry.get("status")
    kind = {"waiting": "question", "limited": "limited", "approval": "approval"}.get(
        str(status), "news"
    )
    if kind == "approval" and entry.get("held_back"):
        kind = "held"
    record = _record(ws.root, task, kind, str(entry.get("question", "")))
    asks = kind in PERMIT and bool((entry.get("permit") or {}).get("rules"))
    rows = [
        [(label, f"crew:{record['token']}:{act}") for label, act in row]
        for row in (PERMIT if asks else BUTTONS).get(kind, ())
    ]
    api = notify.open_api(config, home)
    record["ids"] = _send(config, home, api, key_of(task), text, _keyboard(rows) if rows else None)
    _save(home, record)


def _say(config: notify.Config, home: Path, api: notify.Api, text: str) -> None:
    """Back to where the tap or reply came from."""
    with contextlib.suppress(KeelError):
        notify.send(config, home, None, text, api)


def _carry_on(config: notify.Config, home: Path, api: notify.Api, ws: Workspace, task: str) -> None:
    item = ws.get_item(crew.TODOS, task)
    if _runner in {"*", str(item.fields.get("project") or "")}:
        return
    started = crew.start(ws, item)
    if not started["started"] and started["why"]:
        _say(config, home, api, f"{task}: not started yet, {started['why']}.")


# -- receiving --------------------------------------------------------------------------------------------------------


def said(
    config: notify.Config,
    home: Path,
    api: notify.Api,
    key: str,
    text: str,
    mid: int | None,
    replied: int | None,
    written: float | None,
) -> bool:
    """Words sent to a job, acted on at once. False when `key` is not a job Keel asked about."""
    record = _load(home, key)
    if record is None:
        return False
    old = written is not None and written < record["at"] - notify.CLOCK_SLACK
    if old or (replied is not None and replied not in record["ids"]):
        _say(config, home, api, "That was for an earlier message. Reply to the newest one.")
        return True
    ws = _workspace(record)
    if ws is None:
        _say(config, home, api, "That job is gone.")
        return True
    task = record["task"]
    if not _open(ws, record):
        status = _entry(ws, task).get("status")
        _say(
            config,
            home,
            api,
            "It waits for Claude's limit and carries on by itself."
            if status == "limited"
            else f"{task} is not waiting for an answer.",
        )
        return True
    act = crew.answer if record["sendback"] else crew.reply  # after Send back, "ok" is a correction
    if act(ws, task, text):
        _save(home, {**record, "token": "", "question": "", "kind": "news"})
        notify._react(config, api, mid, "👌")
        _carry_on(config, home, api, ws, task)
    return True


def tap(config: notify.Config, home: Path, api: notify.Api, query: dict[str, Any]) -> bool:
    """A button under a job's message. The caller has already checked that it is the owner's chat."""
    parts = str(query.get("data", "")).split(":")
    if len(parts) != 3 or not TOKEN.match(parts[1]):
        return False
    _, token, act = parts

    def toast(text: str) -> None:
        with contextlib.suppress(KeelError):
            api.call(
                "answerCallbackQuery",
                {"callback_query_id": query.get("id"), "text": text},
                timeout=notify.API_TIMEOUT,
            )

    record = _by_token(home, token)
    ws = _workspace(record) if record else None
    if record is None or ws is None:
        toast(GONE)
        return True
    task, key = record["task"], key_of(record["task"])
    if act == "stop":
        _stop(config, home, api, ws, record, toast)
        return True
    if not _open(ws, record):
        toast(GONE)
        return True
    if act == "read" and record["kind"] == "approval":
        toast("Sending it")
        ids = _send(config, home, api, key, _document(ws, task))
        _save(home, {**record, "ids": record["ids"] + ids})
    elif act == "back" and record["kind"] == "approval":
        toast("Say what to change")
        ids = _send(
            config, home, api, key, f"{task}: reply with what to change.", {"force_reply": True}
        )
        _save(home, {**record, "ids": record["ids"] + ids, "sendback": True})
    elif act in {"approve", "round", "asis", "rec", "permit"}:
        fits = {"approve": "approval", "round": "held", "asis": "held", "rec": "question"}.get(
            act, record["kind"]
        )
        if record["kind"] != fits:
            toast(GONE)
            return True
        _save(home, {**record, "token": "", "question": "", "kind": "news"})  # once
        if act == "permit":
            done = crew.permit(ws, task)
        elif act == "rec":
            done = crew.answer(ws, task, RECOMMENDED)
        else:
            done = crew.approve(ws, task, "asis" if act == "asis" else "")
        toast("Done" if done else GONE)
        if done:
            word = {
                "rec": "your recommendation",
                "asis": "accepted as it is",
                "permit": "allowed",
            }.get(act, "approved")
            _say(config, home, api, f"✅ {task}: {word}.")
            _carry_on(config, home, api, ws, task)
    else:
        toast(GONE)
    return True


def _stop(
    config: notify.Config,
    home: Path,
    api: notify.Api,
    ws: Workspace,
    record: dict[str, Any],
    toast: Any,
) -> None:
    task = record["task"]
    if not crew.hold(ws, task):
        toast("Not stopped")
        _say(config, home, api, f"{task} was started in a terminal: stop it there.")
        return
    entry = _entry(ws, task)
    after = {**record, "token": ""}
    if entry.get("status") == "waiting":  # a reply now carries it on
        after |= {"kind": "question", "question": str(entry.get("question", "")), "at": time.time()}
    _save(home, after)
    toast("Stopped")
    _say(config, home, api, f"⏹ {task} stays held. Reply here or use Crew to carry on.")


def _document(ws: Workspace, task: str) -> str:
    entry = _entry(ws, task)
    card = crew.role_of(ws.root, entry)
    name = crew.document_name(card, entry) if card else ""
    text = crew.documents(ws.root, task).get(name, "")
    return f"{name}\n\n{text}" if text else "The document is not there any more; open Crew."


def status(config: notify.Config, home: Path, api: notify.Api) -> None:
    """`/status` while Unattended mode is on: how it stands, Turn off, and Stop for each running job."""
    state = unattended.load(home)
    text = unattended.describe(home)
    rows: list[list[tuple[str, str]]] = []
    if state:
        rows.append([("⏹ Turn off", f"mode:{state['token']}:off")])
        roots = {e["root"] for e in state["sessions"].values() if e.get("root")}
        for root in sorted(roots):
            with contextlib.suppress(KeelError):
                ws = Workspace.open(root)
                for task, entry in crew.load_state(ws.root).items():
                    if entry.get("status") != "running":
                        continue
                    record = _record(ws.root, task, "running", "")
                    _save(home, record)
                    rows.append([(f"⏹ Stop {task}"[:60], f"crew:{record['token']}:stop")])
    where = notify.REPLY_TO.get() or {"chat_id": config.chat_id}
    payload: dict[str, Any] = {**where, "text": text}
    if rows:
        payload["reply_markup"] = _keyboard(rows)
    with contextlib.suppress(KeelError):
        api.call("sendMessage", payload, timeout=notify.API_TIMEOUT)
