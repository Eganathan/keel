"""Registries: lists of tools published somewhere else (the Tools site), searched by `find_tool`.

A registry is added and refreshed on purpose, by a person, with a command: that is the only time Keel goes online for
it. What it returns is trimmed to a few short fields and kept on this machine (in the user's Keel folder), and the
search reads only that copy, so asking for a tool never touches the network. Everything in a registry is data: it is
shown to the model as a suggestion with its source, and nothing in it is ever run by Keel."""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from keel.connectors import _check_url, tls_context
from keel.errors import KeelError, ValidationError
from keel.projectkey import user_dir

LIST = "registries.json"
MAX_BYTES = 1_000_000
MAX_ENTRIES = 300
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    run: str
    page: str
    params: tuple[str, ...]
    source: str


def _one_line(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _clean(raw: Any, source: str) -> Entry | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str) or not ID.match(raw["id"]):
        return None
    page = _one_line(raw.get("page"), 300)
    params = raw.get("params")
    names = [
        n
        for n in (params if isinstance(params, list) else [])
        if isinstance(n, str) and ID.match(n)
    ]
    return Entry(
        raw["id"],
        _one_line(raw.get("title") or raw["id"], 120),
        _one_line(raw.get("run"), 200),
        page if page.startswith("https://") else "",  # only a secure address is kept
        tuple(names[:20]),
        source,
    )


def _cache(url: str) -> Path:
    return user_dir() / "registries" / f"{hashlib.sha256(url.encode()).hexdigest()[:16]}.json"


def _read_list() -> list[dict[str, Any]]:
    try:
        document = json.loads((user_dir() / LIST).read_text(encoding="utf-8"))
        found = document["registries"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [r for r in found if isinstance(r, dict) and isinstance(r.get("url"), str)]


def _write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def fetch(url: str) -> list[Entry]:
    """Fetch and trim one registry. Raises KeelError (never with a secret in it) on anything wrong; saves nothing."""
    try:
        _check_url(url)
    except KeelError as error:
        raise ValidationError(
            f"a registry address must be https (or this machine): {error}"
        ) from None
    request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 - scheme checked above
    try:
        with urllib.request.urlopen(request, timeout=15, context=tls_context()) as response:  # noqa: S310
            raw = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise ValidationError(f"the registry answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ValidationError("the registry could not be reached") from None
    if len(raw) > MAX_BYTES:
        raise ValidationError("the registry answer is too large")
    try:
        document = json.loads(raw)
    except ValueError:
        raise ValidationError("the registry did not answer with JSON") from None
    tools = document.get("tools") if isinstance(document, dict) else document
    if not isinstance(tools, list):
        raise ValidationError("the registry has no list of tools")
    source = urlparse(url).netloc
    entries = [e for e in (_clean(t, source) for t in tools[:MAX_ENTRIES]) if e is not None]
    if not entries:
        raise ValidationError("the registry lists no usable tools")
    return entries


def _save(url: str, entries: list[Entry]) -> dict[str, Any]:
    now = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    _write(_cache(url), [e.__dict__ | {"params": list(e.params)} for e in entries])
    others = [r for r in _read_list() if r["url"] != url]
    record = {"url": url, "name": urlparse(url).netloc, "fetched": now, "count": len(entries)}
    _write(user_dir() / LIST, {"registries": [*others, record]})
    return record


def add(url: str) -> dict[str, Any]:
    return _save(url, fetch(url))


def refresh() -> list[dict[str, Any]]:
    """Fetch every registry again. One that fails keeps its old copy (the error is raised after the others ran)."""
    done: list[dict[str, Any]] = []
    failed: list[str] = []
    for record in _read_list():
        try:
            done.append(_save(record["url"], fetch(record["url"])))
        except KeelError as error:
            failed.append(f"{record['url']}: {error}")
    if failed:
        raise ValidationError("could not refresh: " + "; ".join(failed))
    return done


def remove(url: str) -> bool:
    kept = [r for r in _read_list() if r["url"] != url]
    existed = len(kept) != len(_read_list())
    _write(user_dir() / LIST, {"registries": kept})
    _cache(url).unlink(missing_ok=True)
    return existed


def listing() -> list[dict[str, Any]]:
    return _read_list()


def entries() -> list[Entry]:
    """Everything remembered from every registry. Reads only local files."""
    found: list[Entry] = []
    for record in _read_list():
        try:
            cached = json.loads(_cache(record["url"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for raw in cached if isinstance(cached, list) else []:
            entry = (
                _clean(raw, str(raw.get("source", record.get("name", ""))))
                if isinstance(raw, dict)
                else None
            )
            if entry is not None:
                found.append(entry)
    return found
