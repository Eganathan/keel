"""Ids made from free text: one place, so every module derives them the same way."""

from __future__ import annotations

import re

_NON_ID = re.compile(r"[^a-z0-9]+")


def slug(text: str, limit: int = 48) -> str:
    """A lowercase id of letters, digits and hyphens made from `text`."""
    return _NON_ID.sub("-", text.lower()).strip("-")[:limit].strip("-") or "item"
