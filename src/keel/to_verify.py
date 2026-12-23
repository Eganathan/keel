"""The builder's "To verify" section: what the owner runs to see the work, kept with the job and tried by Keel.

An agent wrote it, so Keel never runs a command taken from it. For a web page it serves the project its own way (the
owner's command, or what the project looks like) and only opens the page the section names."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from keel import ship
from keel.errors import KeelError

NAME = "verify.md"
LOCAL = {"localhost", "127.0.0.1", "::1"}
_HEAD = re.compile(r"^(#{1,6})\s*To verify\b", re.IGNORECASE)
_LINE = r"(?im)^[\s*_>-]*{}[*_]*\s*:[*_]*[ \t]*`?([^`\n]+?)`?[ \t]*$"

# told to the builder
ASK = """Before that last line, end your reply with a section headed `## To verify`, so the owner can see the work:
a line `RUN: <command>` (write {port} where a server takes its port); for a web page a line `OPEN: </page.html>`,
the path on the running site, not a file on disk; then short steps with a sample to try and what they should see. Work that is not pushed is on no live
site: never send them to one. With nothing to run, say what to open or read. Under that heading put only these;
the rest of your report goes above it."""
# told to whoever checks the work
FOLLOW = """Check the job's To verify steps against the work, as written. Do not run its RUN line and do not start a server:
you may not, and Keel has already opened the page. Read the files and look at pages with `keel shot <file>`. A step that
cannot be checked this way goes in your report as not checked: never stop to ask the owner for it. If a step fails, fix
it or send the work back. If the steps themselves are wrong, put a corrected `## To verify` section in your reply."""


def section(reply: str, folder: Path | None = None) -> str:
    """The text under the `To verify` heading, up to the next heading of its rank."""
    lines = iter(reply.splitlines())
    head = next((found for line in lines if (found := _HEAD.match(line))), None)
    if not head:
        return ""
    fenced, kept = False, []
    for line in lines:  # what is left, after the heading
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(rf"#{{1,{len(head[1])}}}\s", line):
            break
        kept.append(line)
    text = "\n".join(kept).strip()
    return _pages(text, folder) if folder else text


def _pages(text: str, folder: Path) -> str:
    """An OPEN line naming a file of the project means the page that file is, not a path on the site."""
    roots = {f"{folder}/", f"{folder.resolve()}/"}

    def as_path(line: re.Match[str]) -> str:
        said = line[0]
        for root in sorted(roots, key=len, reverse=True):
            said = said.replace(f"file://{root}", "/").replace(root, "/")
        return said

    return re.sub(_LINE.format("OPEN"), as_path, text)


def run_command(text: str) -> str:
    found = re.search(_LINE.format("RUN"), text)
    return found[1].strip() if found else ""


def address(text: str) -> str:
    """What the OPEN line names, when it is a page: a path or an address."""
    found = re.search(_LINE.format("OPEN"), text)
    named = found[1].strip() if found else ""
    return named if named.startswith(("/", "http://", "https://")) else ""


def live(named: str) -> bool:
    return named.startswith("http") and urllib.parse.urlsplit(named).hostname not in LOCAL


def path_of(text: str) -> str:
    """The path to open on the preview, or nothing when the section names no page of this machine."""
    named = address(text)
    if not named or live(named):
        return ""
    parts = urllib.parse.urlsplit(named)
    return urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, parts.fragment))


def joined(url: str, text: str) -> str:
    path = path_of(text)
    return urllib.parse.urljoin(url, path) if path else url


def can_serve(folder: Path, configured: dict[str, str]) -> bool:
    try:
        ship.preview_command(folder, configured, 0)
    except KeelError:
        return False
    return True


def check(project: str, folder: Path, configured: dict[str, str], text: str) -> str:
    """Empty when the page named opens, or there is nothing Keel can open; else what is wrong."""
    named = address(text)
    if not named:
        return ""
    if live(named):
        return f"OPEN names {named}, and work that is not pushed is not there: give a local page"
    if not can_serve(folder, configured):
        return ""
    key = f"check:{project}"
    try:
        url = ship.start_preview(key, folder, configured)
    except KeelError as error:
        return str(error)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this machine only
    try:
        with opener.open(joined(url, text), timeout=30):
            return ""
    except urllib.error.HTTPError as error:
        return f"the page {path_of(text)} answers {error.code}"
    except OSError:
        return f"the page {path_of(text)} did not answer"
    finally:
        ship.stop_preview(key)


def readable(text: str) -> str:
    """The RUN and OPEN lines each on their own when drawn."""
    return re.sub(r"(?im)^([\s*_>-]*(?:RUN|OPEN)[*_]*\s*:.*)$", r"\n\1\n", text).strip()
