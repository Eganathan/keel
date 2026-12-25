"""Removes secrets from anything that leaves the server.

Two layers back up the rule that a result never holds a secret: the data model returns masked fields, and this
scrubber also removes (a) the current value of every environment variable the workspace refers to with a
`secret_ref`, and (b) text that looks like a token or a private key.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from keel import pai
from keel.connectors import load_connectors, secret_variable
from keel.errors import KeelError
from keel.secrets import SecretRef
from keel.store import Workspace

REDACTED = "[removed]"
MIN_SECRET_LENGTH = 4  # a shorter "secret" would blank out ordinary words
_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
    re.compile(r"zapikey=[A-Za-z0-9]{8,}"),
    re.compile(r"bot[0-9]{6,}:[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"(?<![0-9])[0-9]{8,10}:AA[A-Za-z0-9_-]{30,}"),
    re.compile(r"AIza[A-Za-z0-9_-]{35}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
)


def looks_like_secret(text: str) -> bool:
    """Whether `text` holds something shaped like a token or a private key."""
    return any(pattern.search(text) for pattern in _PATTERNS)


def _connector_env_names(root: Path) -> set[str]:
    try:
        settings = load_connectors(root)
    except KeelError:
        return set()
    return {v for c in settings["connectors"].values() if (v := secret_variable(c))}


class Scrubber:
    def __init__(self, workspace: Workspace, environ: Mapping[str, str] | None = None) -> None:
        self._workspace = workspace
        self._environ = pai.environment() if environ is None else environ
        self._values: list[str] = []
        self._learned: set[str] = set()  # secrets read at the moment of use, e.g. from the keychain
        self.refresh()

    def refresh(self) -> None:
        """Re-read which secrets the workspace refers to. Call after a change that may add a reference."""
        names: set[str] = set()
        for collection in self._workspace.list_collections(skip_invalid=True):
            for item in self._workspace.list_items(collection.id, skip_invalid=True):
                names.update(
                    v.name
                    for v in item.fields.values()
                    if isinstance(v, SecretRef) and v.scheme == "env"
                )
        names.update(_config_env_names(self._workspace.config))
        names.update(_connector_env_names(self._workspace.root))
        values = {
            self._environ[n] for n in names if len(self._environ.get(n, "")) >= MIN_SECRET_LENGTH
        }
        self._set(values)

    def _set(self, values: set[str]) -> None:
        # longest first, so a value inside another is safe
        self._values = sorted(values | self._learned, key=len, reverse=True)

    def learn(self, value: str) -> None:
        """Also remove `value` from now on. For a secret Keel reads itself (the keychain), not from the environment."""
        if len(value) >= MIN_SECRET_LENGTH:
            self._learned.add(value)
            self._set(set(self._values))

    def text(self, value: str) -> str:
        for secret in self._values:
            value = value.replace(secret, REDACTED)
        for pattern in _PATTERNS:
            value = pattern.sub(REDACTED, value)
        return value

    def scrub(self, data: Any) -> Any:
        if isinstance(data, str):
            return self.text(data)
        if isinstance(data, list):
            return [self.scrub(v) for v in data]
        if isinstance(data, dict):
            return {self.text(str(k)): self.scrub(v) for k, v in data.items()}
        return data


def _config_env_names(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "secret_ref" and isinstance(value, str) and value.startswith("env:"):
                found.add(value[4:])
            else:
                found |= _config_env_names(value)
    elif isinstance(node, list):
        for value in node:
            found |= _config_env_names(value)
    return found
