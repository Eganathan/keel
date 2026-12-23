"""pai: the owner's one file of environment variables (`NAME=value` lines, values taken literally).

Keel only reads it, to find an `env:NAME` secret that is not in the environment. The values are never copied
into `os.environ`, so the processes Keel starts do not inherit them."""

from __future__ import annotations

import os
import re
from collections import ChainMap
from collections.abc import Mapping
from pathlib import Path

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def path() -> Path:
    given = os.environ.get("PAI_FILE")
    if given:
        return Path(given)
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "pai" / "env"


def values() -> dict[str, str]:
    """Everything in the file; empty when there is none or it cannot be read."""
    try:
        text = path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    found = {}
    for line in text.split("\n"):
        name, separator, value = line.removesuffix("\r").partition("=")
        if separator and _NAME.match(name):
            found[name] = value
    return found


def environment() -> Mapping[str, str]:
    """The environment, with pai's file behind it."""
    return ChainMap(os.environ, values())
