"""What a job's own words set, read from its labelled lines: its goal, the files it may change and its spending
limit."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

_LABEL = re.compile(
    r"^[ \t]*(?:[-*#>][ \t]*)?(?:\*\*)?(goal|project|files|done when|check|budget|date|must not)(?:\*\*)?"
    r"[ \t]*:(?:\*\*)?[ \t]*(.*)$",
    re.IGNORECASE,
)
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# money only: after a `$`, or a bare number with nothing but a currency or punctuation after it, so that
# "30 minutes" and "10k tokens" set no limit
_AMOUNT = re.compile(
    rf"\$\s*({_NUMBER})(?!\w|[.,]\d)|({_NUMBER})(?=\s*(?:usd\b|dollars?\b|$|[.;](?!\d)|\(|,(?!\d)))",
    re.IGNORECASE,
)
_EXTENSION = re.compile(r"[\w-]\.[A-Za-z][A-Za-z0-9]{0,7}$")


def _blocks(lines: list[str]) -> list[tuple[str, str]]:
    """Each labelled line as (label, value). A label with nothing after it takes the indented or bulleted lines
    below."""
    found = []
    for at, line in enumerate(lines):
        if not (match := _LABEL.match(line)):
            continue
        value, end = match[2].strip().strip("*").strip(), at + 1
        if not value:
            below = []
            while end < len(lines) and lines[end].startswith((" ", "\t", "-", "*")):
                if _LABEL.match(lines[end]):
                    break
                below.append(lines[end].strip().lstrip("-* "))
                end += 1
            value = "\n".join(below).strip()
        found.append((match[1].lower(), value))
    return found


def fields(text: str) -> dict[str, str]:
    """The labelled lines; the first of each name counts."""
    found: dict[str, str] = {}
    for name, value in _blocks(text.splitlines()):
        found.setdefault(name, value)
    return found


def _given(value: str) -> bool:
    return value.strip().strip("`.") not in {"", "?"}


def goal(text: str) -> str:
    value = fields(text).get("goal", "")
    return " ".join(value.split()) if _given(value) else ""


def _paths(value: str) -> list[str]:
    """The paths in a `Files:` value. A part that is one word is a path; in a sentence, only what looks like one."""
    found = []
    for part in re.split(r"[,;\n]+", value):
        words = [w.strip("`'\"()[]:").removeprefix("./") for w in part.split()]
        words = [w.rstrip(".") for w in words if w.strip(".?")]
        if words and words[0].lower() == "any":
            return ["any"]
        found += [
            w for w in words if len(words) == 1 or "/" in w or "*" in w or _EXTENSION.search(w)
        ]
    return list(dict.fromkeys(found))


def terms(text: str) -> dict[str, Any]:
    """What the job's own words set for it: the files it may change and its spending limit."""
    said = fields(text)
    paths = _paths(said.get("files", ""))
    amount = _AMOUNT.match(said.get("budget", ""))
    return {
        "allowed": [] if paths == ["any"] else paths,
        "budget": float((amount[1] or amount[2]).replace(",", "")) if amount else None,
    }


def outside(files: list[str], allowed: list[str]) -> list[str]:
    """The changed files that `Files:` did not name. Nothing named: nothing to say."""
    if not allowed:
        return []
    return [
        name
        for name in files
        if not any(
            name == a or name.startswith(a.rstrip("/") + "/") or fnmatch.fnmatch(name, a)
            for a in allowed
        )
    ]
