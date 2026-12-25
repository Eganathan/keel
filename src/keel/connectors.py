"""Outbound connectors: where a message may go, and the transports for Telegram, Cliq and email.

Settings live in `<workspace>/local/connectors.json` (personal, git-ignored, validated against
`spec/schemas/connectors.schema.json`). A secret is only ever a reference to an environment variable. Errors
raised here never contain an address or a token: both can hold a key, so they are replaced by plain words.
HTTPS and SMTP verify certificates against the operating system's trust store, so a network that re-signs
traffic with its own certificate (common at companies) works once that certificate is trusted by the machine.
"""

from __future__ import annotations

import json
import smtplib
import ssl
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import truststore

from keel import pai
from keel.carried import WHY, carried
from keel.errors import KeelError, NotFoundError, ValidationError
from keel.secrets import SecretRef, keychain_has
from keel.spec import validate
from keel.store import _write_json

CHUNK = 4000  # Telegram allows 4096 characters per message
CAPTION = 1024  # and 1024 for a document's caption
MAX_TEXT = 12000
MAX_ATTACHMENT = 20 * 1024 * 1024
TIMEOUT = 15
DEFAULT: dict[str, Any] = {"schema_version": 0, "outbound": "off", "connectors": {}}
Attachment = tuple[str, bytes]  # file name, content


class SendError(KeelError):
    """A message could not be delivered. The text is safe to show: it holds no address and no token."""


def connectors_path(root: Path) -> Path:
    return root / "local" / "connectors.json"


def load_connectors(root: Path) -> dict[str, Any]:
    path = connectors_path(root)
    if not path.is_file() or carried(root):  # one that came with a clone sends nothing
        fresh: dict[str, Any] = json.loads(json.dumps(DEFAULT))
        return fresh
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValidationError(
            "local/connectors.json is not valid JSON", [f"line {error.lineno}"]
        ) from error
    validate("connectors", document)
    return document  # type: ignore[no-any-return]


def save_connectors(root: Path, document: dict[str, Any]) -> None:
    if carried(root):
        raise ValidationError(WHY)
    validate("connectors", document)
    _write_json(connectors_path(root), document)
    gitignore = root / ".gitignore"
    current = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
    if "local/" not in current.splitlines():
        lead = "\n" if current and not current.endswith("\n") else ""
        gitignore.write_text(current + lead + "local/\n", encoding="utf-8")


def secret_variable(connector: dict[str, Any]) -> str | None:
    """The environment variable that holds a connector's secret, or None (a keychain entry, or no secret)."""
    reference = connector.get("secret_ref")
    if reference is None:
        return None
    ref = SecretRef.parse(str(reference))
    return ref.name if ref.scheme == "env" else None


def secret_ready(connector: dict[str, Any], environ: Mapping[str, str] | None = None) -> bool:
    """Whether a connector's secret can be found: no secret needed, the variable is set, or the entry exists.

    A keychain entry is only checked for, never read, so asking never shows an access dialog."""
    reference = connector.get("secret_ref")
    if reference is None:
        return True
    ref = SecretRef.parse(str(reference))
    if ref.scheme == "keychain":
        return keychain_has(ref.name)
    return bool((pai.environment() if environ is None else environ).get(ref.name))


def targets(connector: dict[str, Any]) -> list[str]:
    return sorted(connector.get("chats") or connector.get("recipients") or {})


def resolve_target(name: str, connector: dict[str, Any], to: str | None) -> tuple[str, str]:
    """(target name, address) for a message. Only names defined in the settings can be addressed."""
    if connector["kind"] == "cliq":
        if to:
            raise NotFoundError(f"connector {name} is a single channel: leave `to` out")
        return name, ""
    known: dict[str, str] = connector.get("chats") or connector["recipients"]
    noun = "chat" if connector["kind"] == "telegram" else "recipient"
    names = ", ".join(sorted(known))
    if to is None:
        if len(known) != 1:
            raise NotFoundError(
                f"connector {name} has several {noun}s ({names}): say which with `to`"
            )
        to = next(iter(known))
    if to not in known:
        raise NotFoundError(f"connector {name} has no {noun} named that (known: {names})")
    return to, known[to]


def split_text(text: str, size: int = CHUNK) -> list[str]:
    """Pieces of at most `size` characters, cut at line ends where possible."""
    pieces: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:size])
            line = line[size:]
        if len(current) + len(line) > size:
            pieces.append(current)
            current = ""
        current += line
    if current:
        pieces.append(current)
    return pieces or [""]


def tls_context() -> ssl.SSLContext:
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _is_loopback(host: str | None) -> bool:
    return host in {"127.0.0.1", "localhost", "::1"}


def _check_url(url: str) -> None:
    parsed = urlparse(url)
    if not parsed.hostname or not (
        parsed.scheme == "https" or (parsed.scheme == "http" and _is_loopback(parsed.hostname))
    ):
        raise SendError("the address must be https (plain http only to this machine)")


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # the secret is for this address only


def open_url(request: urllib.request.Request, seconds: float, follow: bool = False) -> Any:
    """Open an address that was checked. A page may move to another https address when `follow` is set; anything
    that carries a secret goes nowhere else."""
    moved = _HttpsOnly() if follow else _NoRedirect()
    secure = urllib.request.HTTPSHandler(context=tls_context())
    return urllib.request.build_opener(moved, secure).open(request, timeout=seconds)


def _request(url: str, body: bytes, content_type: str) -> None:
    _check_url(url)
    request = urllib.request.Request(  # noqa: S310 - the scheme was checked above
        url, data=body, headers={"Content-Type": content_type}, method="POST"
    )
    try:
        with open_url(request, TIMEOUT) as response:
            response.read(65536)
    except urllib.error.HTTPError as error:
        raise SendError(f"the service answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SendError("the service could not be reached") from None


def _post_json(url: str, payload: dict[str, Any]) -> None:
    _request(url, json.dumps(payload).encode("utf-8"), "application/json")


def _post_file(url: str, fields: dict[str, str], field: str, attachment: Attachment) -> None:
    boundary = "keel" + uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    ]
    name, data = attachment
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\n'
        "Content-Type: application/pdf\r\n\r\n".encode()
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    _request(url, b"".join(parts), f"multipart/form-data; boundary={boundary}")


def send_telegram(
    connector: dict[str, Any],
    token: str,
    chat_id: str,
    text: str,
    attachment: Attachment | None = None,
) -> int:
    base = str(connector.get("api_base", "https://api.telegram.org")).rstrip("/")
    sent = 0
    caption = text if attachment and len(text) <= CAPTION else ""
    if text and not caption:
        for piece in split_text(text):
            _post_json(f"{base}/bot{token}/sendMessage", {"chat_id": chat_id, "text": piece})
            sent += 1
    if attachment:
        fields = {"chat_id": chat_id, **({"caption": caption} if caption else {})}
        _post_file(f"{base}/bot{token}/sendDocument", fields, "document", attachment)
        sent += 1
    return sent


def send_cliq(webhook: str, text: str, attachment: Attachment | None = None) -> int:
    if attachment:
        files = webhook.replace("/message?", "/files?", 1)
        _post_file(files, {"comments": json.dumps([text[:CHUNK]])}, "file", attachment)
        return 1
    pieces = split_text(text)
    for piece in pieces:
        _post_json(webhook, {"text": piece})
    return len(pieces)


def send_email(
    connector: dict[str, Any],
    password: str | None,
    address: str,
    subject: str,
    text: str,
    attachment: Attachment | None = None,
) -> int:
    host = str(connector["host"])
    security = connector.get("security", "starttls")
    if security == "none" and not _is_loopback(host):
        raise SendError("plain SMTP is only allowed to this machine; use starttls or ssl")
    port = int(connector.get("port", 465 if security == "ssl" else 587))
    message = EmailMessage()
    message["From"] = connector["from"]
    message["To"] = address
    message["Subject"] = " ".join(subject.split())  # one line: a newline here could add headers
    message.set_content(text)
    if attachment:
        message.add_attachment(
            attachment[1], maintype="application", subtype="pdf", filename=attachment[0]
        )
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
            server.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise SendError("the mail server rejected the login") from None
    except smtplib.SMTPResponseException as error:
        raise SendError(f"the mail server refused the message (code {error.smtp_code})") from None
    except (smtplib.SMTPException, OSError, TimeoutError, ssl.SSLError):
        raise SendError("the mail server could not be reached, or the connection failed") from None
    return 1
