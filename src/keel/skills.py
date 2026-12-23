"""Skills the crew follows: published somewhere else (a `skill.md` at a web address) and kept here as a saved copy,
or written here by the owner. A role can be given one for every job, and the owner can name one with @ for a single
job. Nothing is fetched while an agent works: a changed skill is shown as a difference first, and the copy changes
only when the owner accepts it."""

from __future__ import annotations

import difflib
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from keel.connectors import _check_url, tls_context
from keel.errors import KeelError, ValidationError

KINDS = ("skill", "spec", "resource")  # how to work, what to meet, what to read
MAX_BYTES = 60_000
PROMPT_CAP = 32_000  # characters of one skill in a prompt
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")


def name_of(url: str) -> str:
    """`https://example.com/skills/test-strategy/skill.md` is `test-strategy`."""
    parts = [p for p in urlparse(url).path.split("/") if p]
    if parts and parts[-1].lower() == "skill.md":
        parts = parts[:-1]
    name = Path(parts[-1]).stem.lower() if parts else ""
    if name == "llms":  # every site calls its file that, so the site is the name
        name = (urlparse(url).hostname or "").split(".")[0]
    if not _NAME.fullmatch(name):
        raise ValidationError("a skill address ends in <name>/skill.md or <name>.md")
    return name


def path_of(root: Path, name: str, pending: bool = False) -> Path:
    if not _NAME.fullmatch(name):
        raise ValidationError("that is not a skill name")
    return root / "crew" / "skills" / f"{name}.{'new' if pending else 'md'}"


def saved(root: Path, name: str, pending: bool = False) -> str:
    try:
        return path_of(root, name, pending).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def fetch(url: str) -> str:
    try:
        _check_url(url)
    except KeelError:
        raise ValidationError("a skill address must be https (or this machine)") from None
    request = urllib.request.Request(url, headers={"Accept": "text/markdown, text/plain"})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=15, context=tls_context()) as response:  # noqa: S310
            raw = bytes(response.read(MAX_BYTES + 1))
    except urllib.error.HTTPError as error:
        raise ValidationError(f"{url} answered HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ValidationError(f"{url} could not be reached") from None
    text = raw.decode("utf-8", errors="replace").strip()
    if len(raw) > MAX_BYTES or not text or text.lower().startswith(("<!doctype", "<html")):
        raise ValidationError(f"{url} is not a Markdown skill file of a sensible size")
    return text + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def library(root: Path) -> list[str]:
    """Every skill kept here, by name."""
    return sorted(
        p.stem for p in (root / "crew" / "skills").glob("*.md") if _NAME.fullmatch(p.stem)
    )


def source(root: Path, name: str) -> str:
    """The address a saved copy came from; "" for one written here."""
    try:
        return path_of(root, name).with_suffix(".url").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def kind_of(root: Path, name: str) -> str:
    try:
        kind = path_of(root, name).with_suffix(".kind").read_text(encoding="utf-8").strip()
    except OSError:
        return KINDS[0]
    return kind if kind in KINDS else KINDS[0]


def set_kind(root: Path, name: str, kind: str) -> None:
    if kind not in KINDS:
        raise ValidationError(f"it is one of: {', '.join(KINDS)}")
    path = path_of(root, name).with_suffix(".kind")
    if kind == KINDS[0]:
        path.unlink(missing_ok=True)
    else:
        _write(path, kind + "\n")


def set_source(root: Path, name: str, url: str) -> None:
    _write(path_of(root, name).with_suffix(".url"), url + "\n")


def name_for(root: Path, url: str) -> str:
    """What the copy of this address is called here: the owner may have renamed it."""
    return next((n for n in library(root) if source(root, n) == url), "") or name_of(url)


def rename(root: Path, old: str, new: str) -> None:
    if not _NAME.fullmatch(new):
        raise ValidationError("a name is small letters, numbers and dashes")
    if not saved(root, old):
        raise ValidationError(f"there is nothing called {old}")
    if saved(root, new):
        raise ValidationError(f"there is already something called {new}")
    for suffix in (".md", ".new", ".url", ".kind"):
        path = path_of(root, old).with_suffix(suffix)
        if path.is_file():
            path.replace(path_of(root, new).with_suffix(suffix))


def keep(root: Path, url: str) -> str:
    """The first copy of a skill, saved as it is: the owner chose the address just now."""
    name = name_for(root, url)
    if not saved(root, name):
        _write(path_of(root, name), fetch(url))
    if not source(root, name):
        set_source(root, name, url)
    return name


def write(root: Path, name: str, text: str, kind: str = "") -> None:
    """A skill in the owner's own words. A changed copy keeps its address, so looking for updates shows what
    differs and the owner decides."""
    path = path_of(root, name)
    if not text.strip() or len(text.encode()) > MAX_BYTES:
        raise ValidationError("a skill needs some text, of a sensible size")
    if kind:
        set_kind(root, name, kind)
    _write(path, text.strip() + "\n")
    path_of(root, name, pending=True).unlink(missing_ok=True)


def forget(root: Path, name: str) -> None:
    for path in (path_of(root, name), path_of(root, name, pending=True)):
        path.unlink(missing_ok=True)
    for suffix in (".url", ".kind"):
        path_of(root, name).with_suffix(suffix).unlink(missing_ok=True)


def mentioned(root: Path, texts: list[str]) -> list[str]:
    """What is kept here and named in what the owner wrote, as @name or with its kind (@spec:name), in order."""
    have = set(library(root))
    found: dict[str, None] = {}
    for text in texts:
        for kind, name in re.findall(r"(?<![\w.@/])@(?:([a-z]+):)?([a-z0-9][a-z0-9-]*)", text):
            if name in have and kind in {"", kind_of(root, name)}:
                found[name] = None
    return list(found)


def check(root: Path, url: str) -> str:
    """The difference between the saved copy and what is published now, kept aside to be accepted. "" if none."""
    name = name_for(root, url)
    now, before = fetch(url), saved(root, name)
    pending = path_of(root, name, pending=True)
    if now == before:
        pending.unlink(missing_ok=True)
        return ""
    _write(pending, now)
    lines = difflib.unified_diff(
        before.splitlines(), now.splitlines(), "saved", "published", lineterm=""
    )
    return "\n".join(lines)


def accept(root: Path, name: str) -> bool:
    """Take exactly the text that was shown."""
    pending = path_of(root, name, pending=True)
    if not pending.is_file():
        return False
    pending.replace(path_of(root, name))
    return True
