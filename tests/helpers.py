"""Shared test data. Fake values only."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from keel.model import Collection, FieldDef, FieldValue, Item

ACCOUNTS = Collection(
    id="test-accounts",
    title="Test accounts",
    description="Accounts used by tests and demos.",
    fields=(
        FieldDef("email", "text", "Email", True),
        FieldDef("password", "secret", "Password"),
        FieldDef("data_center", "text"),
        FieldDef("visits", "number"),
        FieldDef("since", "date"),
        FieldDef("labels", "tags"),
        FieldDef("home", "url"),
    ),
)

LINKS = Collection(
    id="product-links",
    title="Product links",
    description="Links to the product's public pages.",
    view="links",
)


def make_item(
    item_id: str = "staging-admin",
    *,
    collection: str = "test-accounts",
    title: str = "Staging admin account",
    description: str = "Admin user of the staging workspace.",
    parent: str | None = None,
    fields: dict[str, FieldValue] | None = None,
    url: str | None = None,
    last_verified: str | None = None,
) -> Item:
    return Item(
        id=item_id,
        collection=collection,
        title=title,
        description=description,
        parent=parent,
        url=url,
        last_verified=last_verified,
        fields=fields if fields is not None else {"email": "qa@example.com"},
    )


class FakeOS:
    """Stands in for the operating system's keychain command: records what was asked, answers from a dict."""

    def __init__(self, entries: dict[str, str], platform: str = "darwin") -> None:
        self.entries = entries
        self.platform = platform
        self.asked: list[list[str]] = []

    def __call__(self, command: list[str]) -> str | None:
        self.asked.append(command)
        name = command[command.index("-a") + 1] if "-a" in command else command[-1]
        if name not in self.entries:
            return None
        return (
            self.entries[name] + "\n"
            if ("-w" in command or "lookup" in command)
            else "attributes\n"
        )


# -- a stand-in for the Telegram Bot API, for tests that must not leave the machine --------------------------


class FakeTelegram:
    """Answers `POST /bot<token>/<method>` from a table, and remembers each call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.replies: dict[str, tuple[int, dict[str, Any]]] = {}
        self.updates: list[dict[str, Any]] = []  # what getUpdates hands out, by update_id
        self.next_message_id = 100
        self.next_thread = 500
        self.fail_once: dict[
            str, tuple[int, dict[str, Any]]
        ] = {}  # a method's next call fails, then works again

    def say(
        self,
        text: str,
        *,
        chat: int = 42,
        reply_to: int | None = None,
        at: float | None = None,
        sender: int | None = None,
        thread: int | None = None,
    ) -> None:
        """A message from a person to the bot, as it would arrive. A negative `chat` is a group (supergroup)."""
        number = len(self.updates) + 1
        message: dict[str, Any] = {
            "message_id": 1000 + number,
            "chat": {"id": chat, "type": "supergroup" if chat < 0 else "private"},
            "text": text,
            "date": int(time.time() if at is None else at),
        }
        if chat < 0 or sender is not None:
            message["from"] = {"id": 42 if sender is None else sender}
        if thread is not None:
            message["message_thread_id"] = thread
        if reply_to is not None:
            message["reply_to_message"] = {"message_id": reply_to}
        self.updates.append({"update_id": number, "message": message})

    def tap(self, data: str, *, message_id: int, chat: int = 42) -> None:
        """A person pressing an inline button."""
        number = len(self.updates) + 1
        self.updates.append(
            {
                "update_id": number,
                "callback_query": {
                    "id": f"cb{number}",
                    "data": data,
                    "from": {"id": chat},
                    "message": {"message_id": message_id, "chat": {"id": chat, "type": "private"}},
                },
            }
        )

    def sent(self, method: str = "sendMessage") -> list[dict[str, Any]]:
        return [payload for name, payload in self.calls if name == method]

    def reply(self, method: str, status: int, document: dict[str, Any]) -> None:
        self.replies[method] = (status, document)

    def make_group_ready(self) -> None:
        """A forum group where the bot is an admin who may manage topics."""
        self.reply("getChat", 200, {"ok": True, "result": {"is_forum": True}})
        self.reply("getMe", 200, {"ok": True, "result": {"id": 7, "username": "keel_test_bot"}})
        self.reply(
            "getChatMember",
            200,
            {"ok": True, "result": {"status": "administrator", "can_manage_topics": True}},
        )


def start_fake_telegram() -> tuple[FakeTelegram, str, Callable[[], None]]:
    """Start the fake on a free local port. Returns it, its base address and a function that stops it."""
    state = FakeTelegram()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            method = self.path.rsplit("/", 1)[-1]
            state.calls.append((method, json.loads(body or b"{}")))
            payload = state.calls[-1][1]
            if method in state.fail_once:
                status, document = state.fail_once.pop(method)
            elif method == "createForumTopic" and method not in state.replies:
                state.next_thread += 1
                status, document = (
                    200,
                    {"ok": True, "result": {"message_thread_id": state.next_thread}},
                )
            elif method == "getUpdates" and method not in state.replies:
                start = int(payload.get("offset", 0))
                found = [u for u in state.updates if u["update_id"] >= start]
                status, document = 200, {"ok": True, "result": found}
            elif (
                method == "sendMessage"
                and method not in state.replies
                and state.updates is not None
            ):
                state.next_message_id += 1
                status, document = (
                    200,
                    {"ok": True, "result": {"message_id": state.next_message_id}},
                )
            else:
                status, document = state.replies.get(method, (200, {"ok": True, "result": {}}))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(document).encode())

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return state, f"http://127.0.0.1:{server.server_port}", server.shutdown
