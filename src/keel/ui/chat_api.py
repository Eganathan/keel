"""The main chat's API. Sending a message is a person's act, made in their own browser, and is written to the audit
log. Nothing here makes a job: a card's Start crew goes the way the Crew page's does."""

from __future__ import annotations

from typing import Any

from keel import chat
from keel.errors import ConflictError, ValidationError
from keel.minimd import to_html
from keel.tools import Audit

Query = dict[str, list[str]]


def _audit(state: Any, what: str) -> None:
    Audit(state.workspace().root / "local" / "audit.jsonl").record(what, True, "chat", "main", "ui")


def api_chat(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    since = (query.get("since") or ["0"])[0]
    seen = chat.view(state.workspace(), int(since) if since.isdigit() else 0)
    for row in seen["rows"]:
        if row["who"] in {"chat", "keel"}:  # agents write Markdown
            row["html"] = to_html(str(row["text"]))
    return seen


def api_send(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    text, model = body.get("text"), body.get("model")
    if not isinstance(text, str) or not isinstance(model, str):
        raise ValidationError("text and model are needed")
    chat.send(state.workspace(), text, model)
    _audit(state, "chat_send")
    return {"ok": True}


def api_stop(state: Any, _q: Query, _body: Any) -> dict[str, Any]:
    if not chat.stop(state.workspace()):
        raise ConflictError("it is not answering")
    _audit(state, "chat_stop")
    return {"ok": True}


GET = {"/api/chat": api_chat}
POST = {"/api/chat/send": api_send, "/api/chat/stop": api_stop}
