"""Outbound messages: Telegram and Cliq. A local HTTP server stands in for both; nothing leaves the machine."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from keel.cli import main
from keel.doctor import diagnose
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

TOKEN = ":".join(["123456789", "A" * 30])  # a fake bot token, built in parts for the secret scan
HOOK_KEY = "fake-hook-" + "key"


class Remote:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.status = 200


@pytest.fixture
def remote() -> Iterator[tuple[Remote, str]]:
    state = Remote()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            kind = self.headers.get("Content-Type", "")
            parsed = json.loads(body or b"{}") if "json" in kind else {"_raw": body, "_type": kind}
            state.requests.append((self.path, parsed))
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": state.status == 200}).encode())

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setenv("KEEL_TEST_TOKEN", TOKEN)
    workspace = Workspace.init(tmp_path / "p" / ".keel", "Connectors")
    install_tracker(workspace)
    return workspace


def configure(ws: Workspace, base: str, *, outbound: str = "confirm") -> None:
    document = {
        "schema_version": 0,
        "outbound": outbound,
        "connectors": {
            "me": {
                "kind": "telegram",
                "secret_ref": "env:KEEL_TEST_TOKEN",
                "chats": {"me": "42", "team": "-1001"},
                "api_base": base,
            },
            "qa": {"kind": "cliq", "secret_ref": "env:KEEL_TEST_HOOK"},
        },
    }
    (ws.root / "local").mkdir(exist_ok=True)
    (ws.root / "local" / "connectors.json").write_text(json.dumps(document), encoding="utf-8")


def send(box: Toolbox, **args: object) -> Any:
    return box.call("send_message", {"connector": "me", "to": "me", "text": "hello", **args})


# -- availability -------------------------------------------------------------------------------------------


def test_outbound_tools_are_hidden_until_configured_and_enabled(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    def names(*, read_only: bool = False) -> set[str]:
        return {t.name for t in Toolbox(ws, read_only=read_only).tools()}

    assert "send_message" not in names()
    configure(ws, remote[1], outbound="off")
    assert "send_message" not in names()
    with pytest.raises(ToolError):
        send(Toolbox(ws))
    configure(ws, remote[1], outbound="confirm")
    assert "send_message" in names()
    assert "send_message" not in names(read_only=True)
    assert "list_connectors" in names(read_only=True)


def test_list_connectors_shows_names_and_targets_but_no_secret(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    configure(ws, remote[1])
    result = Toolbox(ws).call("list_connectors")
    assert result["outbound"] == "confirm"
    by_name = {c["name"]: c for c in result["connectors"]}
    assert by_name["me"]["kind"] == "telegram" and by_name["me"]["targets"] == ["me", "team"]
    assert (
        by_name["me"]["ready"] is True and by_name["qa"]["ready"] is False
    )  # its variable is not set
    dumped = json.dumps(result)
    assert TOKEN not in dumped and "42" not in dumped and "KEEL_TEST_TOKEN" not in dumped


# -- sending ------------------------------------------------------------------------------------------------


def test_confirm_mode_previews_first_and_sends_on_the_identical_second_call(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    state, base = remote
    configure(ws, base)
    box = Toolbox(ws)
    first = send(box)
    assert first["status"] == "preview" and first["text"] == "hello" and state.requests == []
    second = send(box)
    assert second["status"] == "sent" and second["chunks"] == 1
    path, body = state.requests[0]
    assert path == f"/bot{TOKEN}/sendMessage" and body == {"chat_id": "42", "text": "hello"}
    assert send(box)["status"] == "preview"  # the confirmation was used up
    assert send(box, text="different")["status"] == "preview"  # and does not carry to other content


def test_on_mode_sends_immediately(ws: Workspace, remote: tuple[Remote, str]) -> None:
    configure(ws, remote[1], outbound="on")
    assert send(Toolbox(ws))["status"] == "sent"


def test_only_named_targets_can_be_addressed(ws: Workspace, remote: tuple[Remote, str]) -> None:
    configure(ws, remote[1], outbound="on")
    box = Toolbox(ws)
    for bad in ("999", "ghost"):
        with pytest.raises(ToolError) as caught:
            send(box, to=bad)
        assert "me" in str(caught.value) and "team" in str(caught.value)
    with pytest.raises(ToolError):  # a raw chat id is not even a valid name
        send(box, to="-1001")
    with pytest.raises(ToolError):
        box.call("send_message", {"connector": "ghost", "text": "x"})
    assert remote[0].requests == []


def test_secret_values_are_removed_from_outgoing_text(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    state, base = remote
    configure(ws, base, outbound="on")
    result = send(Toolbox(ws), text=f"the token is {TOKEN} ok")
    assert result["redacted"] is True
    assert TOKEN not in json.dumps(state.requests[0][1])


def test_a_failed_send_reveals_neither_token_nor_address(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    state, base = remote
    state.status = 401
    configure(ws, base, outbound="on")
    with pytest.raises(ToolError) as caught:
        send(Toolbox(ws))
    message = str(caught.value)
    assert "401" in message and TOKEN not in message and base not in message
    audit = (ws.root / "local" / "audit.jsonl").read_text()
    assert '"ok": false' in audit and TOKEN not in audit


def test_long_text_is_split_and_huge_text_is_refused(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    state, base = remote
    configure(ws, base, outbound="on")
    box = Toolbox(ws)
    assert send(box, text="line\n" * 1800)["chunks"] == 3
    assert all(len(body["text"]) <= 4096 for _, body in state.requests)
    with pytest.raises(ToolError):
        send(box, text="x" * 13000)


def test_a_runaway_sender_is_stopped(
    ws: Workspace, remote: tuple[Remote, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(ws, remote[1], outbound="on")
    monkeypatch.setattr(Toolbox, "MAX_SENDS_PER_HOUR", 2)
    box = Toolbox(ws)
    send(box)
    send(box)
    with pytest.raises(ToolError) as caught:
        send(box)
    assert "limit" in str(caught.value)


def test_the_audit_names_the_connector_and_target_never_the_text(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    configure(ws, remote[1], outbound="on")
    send(Toolbox(ws), text="private words")
    audit = (ws.root / "local" / "audit.jsonl").read_text()
    assert '"tool": "send_message"' in audit and '"collection": "me"' in audit
    assert '"item": "me"' in audit and "private words" not in audit


def test_cliq_posts_json_text_to_the_webhook(
    ws: Workspace, remote: tuple[Remote, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, base = remote
    monkeypatch.setenv(
        "KEEL_TEST_HOOK", f"{base}/api/v2/channelsbyname/qa/message?zapikey={HOOK_KEY}"
    )
    configure(ws, base, outbound="on")
    result = Toolbox(ws).call("send_message", {"connector": "qa", "text": "report ready"})
    assert result["status"] == "sent"
    path, body = state.requests[0]
    assert path.endswith(f"zapikey={HOOK_KEY}") and body == {"text": "report ready"}
    state.status = 500
    with pytest.raises(ToolError) as caught:
        Toolbox(ws).call("send_message", {"connector": "qa", "text": "again"})
    assert HOOK_KEY not in str(caught.value) and base not in str(caught.value)


def test_plain_http_to_a_remote_host_is_refused(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_TEST_HOOK", "http://example.com/hook?zapikey=" + HOOK_KEY)
    configure(ws, "http://example.com", outbound="on")
    box = Toolbox(ws)
    for call in (
        {"connector": "qa", "text": "x"},
        {"connector": "me", "to": "me", "text": "x"},
    ):
        with pytest.raises(ToolError) as caught:
            box.call("send_message", call)
        assert "https" in str(caught.value)


# -- the command line ---------------------------------------------------------------------------------------


@pytest.fixture
def project(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(ws.root.parent)
    return ws.root.parent


def test_connect_telegram_writes_references_only_and_turns_sending_on_in_confirm_mode(
    ws: Workspace, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "connect",
                "telegram",
                "--name",
                "me",
                "--token-env",
                "KEEL_TEST_TOKEN",
                "--chat",
                "me=42",
            ]
        )
        == 0
    )
    text = (ws.root / "local" / "connectors.json").read_text()
    data = json.loads(text)
    assert data["outbound"] == "confirm" and TOKEN not in text
    assert data["connectors"]["me"]["secret_ref"] == "env:KEEL_TEST_TOKEN"
    assert data["connectors"]["me"]["chats"] == {"me": "42"}
    assert "local/" in (ws.root / ".gitignore").read_text()
    assert main(["connectors"]) == 0
    assert "me" in capsys.readouterr().out
    assert diagnose(ws.root).ok


def test_connect_cliq_and_a_bad_variable_name(project: Path) -> None:
    assert main(["connect", "cliq", "--name", "qa", "--webhook-env", "KEEL_TEST_HOOK"]) == 0
    assert main(["connect", "cliq", "--name", "bad", "--webhook-env", "not a name"]) == 1


def test_send_from_the_command_line_needs_no_second_call(
    ws: Workspace, remote: tuple[Remote, str], project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state, base = remote
    configure(ws, base, outbound="confirm")
    assert main(["send", "me", "--to", "me", "--text", "from the shell"]) == 0
    assert state.requests[0][1]["text"] == "from the shell"
    assert main(["send", "me", "--to", "me", "--briefing"]) == 0
    assert "Keel:" in state.requests[1][1]["text"]
    assert main(["send", "me", "--to", "me"]) == 1  # nothing to send
    assert "need" in capsys.readouterr().err


def test_the_doctor_checks_the_connectors_file(
    ws: Workspace, remote: tuple[Remote, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(ws, remote[1])
    findings = diagnose(ws.root).findings
    assert [f.code for f in findings] == ["secret"] and "KEEL_TEST_HOOK" in findings[0].message
    (ws.root / "local" / "connectors.json").write_text("{", encoding="utf-8")
    assert not diagnose(ws.root).ok


# -- attachments ---------------------------------------------------------------------------------------------

PDF = b"%PDF-1.4 fake report bytes"


def make_report(ws: Workspace, name: str = "weekly.pdf") -> None:
    folder = ws.root / "local" / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(PDF)


def test_telegram_sends_a_report_as_a_document_with_a_caption(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    state, base = remote
    configure(ws, base, outbound="on")
    make_report(ws)
    result = send(Toolbox(ws), text="Weekly report", attachment="weekly.pdf")
    assert result["status"] == "sent"
    path, body = state.requests[0]
    raw = body["_raw"]
    assert path == f"/bot{TOKEN}/sendDocument" and body["_type"].startswith("multipart/form-data")
    assert b'name="chat_id"' in raw and b"42" in raw
    assert b'name="caption"' in raw and b"Weekly report" in raw
    assert b'filename="weekly.pdf"' in raw and PDF in raw


def test_only_files_made_by_render_report_can_be_attached(
    ws: Workspace, remote: tuple[Remote, str]
) -> None:
    configure(ws, remote[1], outbound="on")
    (ws.root / "keel.config.json").touch()
    box = Toolbox(ws)
    for bad in ("../keel.config.json", "/etc/passwd", "notes.txt", "a/b.pdf"):
        with pytest.raises(ToolError):
            send(box, attachment=bad)
    with pytest.raises(ToolError) as caught:
        send(box, attachment="missing.pdf")
    assert "render_report" in str(caught.value)
    assert remote[0].requests == []


def test_cliq_uploads_the_report_with_the_text_as_its_comment(
    ws: Workspace, remote: tuple[Remote, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, base = remote
    monkeypatch.setenv(
        "KEEL_TEST_HOOK", f"{base}/api/v2/channelsbyname/qa/message?zapikey={HOOK_KEY}"
    )
    configure(ws, base, outbound="on")
    make_report(ws)
    Toolbox(ws).call(
        "send_message", {"connector": "qa", "text": "report ready", "attachment": "weekly.pdf"}
    )
    path, body = state.requests[0]
    assert path.startswith("/api/v2/channelsbyname/qa/files?") and HOOK_KEY in path
    assert b'name="comments"' in body["_raw"] and b'["report ready"]' in body["_raw"]
    assert b'filename="weekly.pdf"' in body["_raw"] and PDF in body["_raw"]


# -- email --------------------------------------------------------------------------------------------------


class Mailbox:
    def __init__(self) -> None:
        self.messages: list[bytes] = []


@pytest.fixture
def smtp() -> Iterator[tuple[Mailbox, int]]:
    import socketserver

    box = Mailbox()

    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            def say(line: str) -> None:
                self.wfile.write(line.encode() + b"\r\n")

            say("220 fake ready")
            while True:
                line = self.rfile.readline().decode(errors="replace").strip()
                if not line:
                    return
                verb = line.split(" ")[0].upper()
                if verb in {"EHLO", "HELO"}:
                    say("250 fake")
                elif verb in {"MAIL", "RCPT", "RSET", "NOOP"}:
                    say("250 ok")
                elif verb == "DATA":
                    say("354 go ahead")
                    data = b""
                    while not data.endswith(b"\r\n.\r\n"):
                        data += self.rfile.readline()
                    box.messages.append(data[:-5])
                    say("250 queued")
                elif verb == "QUIT":
                    say("221 bye")
                    return
                else:
                    say("502 no")

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield box, server.server_address[1]
    server.shutdown()
    server.server_close()


def configure_mail(ws: Workspace, port: int, host: str = "127.0.0.1") -> None:
    document = {
        "schema_version": 0,
        "outbound": "on",
        "connectors": {
            "mail": {
                "kind": "email",
                "host": host,
                "port": port,
                "security": "none",
                "from": "keel@example.com",
                "recipients": {"me": "me@example.com", "boss": "boss@example.com"},
            }
        },
    }
    (ws.root / "local").mkdir(exist_ok=True)
    (ws.root / "local" / "connectors.json").write_text(json.dumps(document), encoding="utf-8")


def test_email_sends_text_and_the_report_to_a_named_recipient(
    ws: Workspace, smtp: tuple[Mailbox, int]
) -> None:
    import email
    import email.policy

    mailbox, port = smtp
    configure_mail(ws, port)
    make_report(ws)
    box = Toolbox(ws)
    result = box.call(
        "send_message",
        {
            "connector": "mail",
            "to": "me",
            "subject": "Weekly",
            "text": "See attached.",
            "attachment": "weekly.pdf",
        },
    )
    assert result["status"] == "sent"
    message = email.message_from_bytes(mailbox.messages[0], policy=email.policy.default)
    assert message["To"] == "me@example.com" and message["From"] == "keel@example.com"
    assert message["Subject"] == "Weekly"
    parts = list(message.walk())
    assert any(
        p.get_content_type() == "text/plain" and "See attached." in p.get_content() for p in parts
    )
    pdf = next(p for p in parts if p.get_filename() == "weekly.pdf")
    assert pdf.get_content() == PDF


def test_email_headers_cannot_be_injected_and_only_named_recipients_work(
    ws: Workspace, smtp: tuple[Mailbox, int]
) -> None:
    import email
    import email.policy

    mailbox, port = smtp
    configure_mail(ws, port)
    box = Toolbox(ws)
    box.call(
        "send_message",
        {"connector": "mail", "to": "me", "subject": "Hi\nBcc: evil@example.com", "text": "x"},
    )
    message = email.message_from_bytes(mailbox.messages[0], policy=email.policy.default)
    assert message["Bcc"] is None  # the newline was flattened, so no header was added
    assert message["Subject"] == "Hi Bcc: evil@example.com" and message["To"] == "me@example.com"
    with pytest.raises(ToolError):
        box.call("send_message", {"connector": "mail", "to": "evil@example.com", "text": "x"})
    with pytest.raises(ToolError):
        box.call("send_message", {"connector": "mail", "text": "x"})  # two recipients: say which


def test_plain_smtp_is_refused_except_to_this_machine(ws: Workspace) -> None:
    configure_mail(ws, 25, host="mail.example.com")
    with pytest.raises(ToolError) as caught:
        Toolbox(ws).call("send_message", {"connector": "mail", "to": "me", "text": "x"})
    assert "machine" in str(caught.value)


def test_list_connectors_shows_recipient_names_not_addresses(
    ws: Workspace, smtp: tuple[Mailbox, int]
) -> None:
    configure_mail(ws, smtp[1])
    result = Toolbox(ws).call("list_connectors")
    mail = result["connectors"][0]
    assert mail["targets"] == ["boss", "me"] and mail["ready"] is True  # no password needed
    assert "example.com" not in json.dumps(result)
