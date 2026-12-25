"""Places that publish skills, specs and things to read: any site with an `llms.txt` list. It is read only when the
owner opens Browse, and one page of it only when they look at that page."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

from keel import skills
from keel.errors import KeelError, ValidationError

FRESH = 600  # seconds a list is kept in memory
CAP = 1000  # entries of one list
_LINE = re.compile(r"[-*] \[([^\]]{1,200})\]\(([^)\s]{1,500})\)(?::\s*(.*))?")
_read: dict[str, tuple[float, list[Entry]]] = {}


@dataclass(frozen=True)
class Entry:
    name: str
    title: str
    about: str
    kind: str
    url: str


def parse(text: str, address: str) -> list[Entry]:
    """The list's links, by the heading they stand under. Only pages of the list's own site are offered."""
    found: dict[str, Entry] = {}
    kind = skills.KINDS[2]
    for line in text.splitlines():
        if line.startswith("## "):
            head = line.lower()
            kind = "spec" if "spec" in head else "skill" if "skill" in head else "resource"
        elif match := _LINE.match(line.strip()):
            url = urljoin(address, match[2])
            if urlparse(url)[:2] != urlparse(address)[:2]:
                continue
            try:
                name = skills.name_of(url)
            except KeelError:
                continue
            found.setdefault(url, Entry(name, match[1], (match[3] or "")[:300], kind, url))
    return list(found.values())[:CAP]


def entries(address: str) -> list[Entry]:
    at, known = _read.get(address, (0.0, []))
    if not known or time.monotonic() - at > FRESH:
        known = parse(skills.fetch(address), address)
        _read[address] = (time.monotonic(), known)
    return known


def browse(root: Path, addresses: list[str]) -> dict[str, list[dict[str, object]]]:
    """Every entry of every list, and which are kept here already. One list that cannot be read hides no other."""
    have = set(skills.library(root))
    found: list[dict[str, object]] = []
    failed: list[dict[str, object]] = []
    for address in addresses:
        site = urlparse(address).hostname or address
        try:
            listed = entries(address)
        except KeelError as error:
            failed.append({"site": site, "error": str(error)})
            continue
        found += [{**asdict(e), "site": site, "kept": e.name in have} for e in listed]
    return {"entries": found, "failed": failed}


def look(addresses: list[str], url: str) -> str:
    """The text of one listed page, to read before keeping it."""
    if not any(e.url == url for address in addresses for e in entries(address)):
        raise ValidationError("that page is not in one of your catalogues")
    return skills.fetch(url)
