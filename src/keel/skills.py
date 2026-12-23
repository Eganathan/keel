"""Skills a role follows, published somewhere else (a `skill.md` at a web address) and kept here as a saved copy.
Nothing is fetched while an agent works: a changed skill is shown as a difference first, and the copy changes only
when the owner accepts it."""

from __future__ import annotations

import difflib
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from keel.connectors import _check_url, tls_context
from keel.errors import KeelError, ValidationError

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


def keep(root: Path, url: str) -> str:
    """The first copy of a skill, saved as it is: the owner chose the address just now."""
    name = name_of(url)
    if not saved(root, name):
        _write(path_of(root, name), fetch(url))
    return name


def check(root: Path, url: str) -> str:
    """The difference between the saved copy and what is published now, kept aside to be accepted. "" if none."""
    name = name_of(url)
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
