"""Secret references. A secret is never stored: only `env:NAME` or `keychain:NAME` is.

Resolving happens inside the core, at the moment a tool needs the value, and the value is never returned to
callers that talk to a model. Everything that shows an item shows MASK in place of a reference's value.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

from keel.errors import SecretError, ValidationError

MASK = "••••"
_REF = re.compile(r"^(env|keychain):([A-Za-z0-9_.-]+)$")


@dataclass(frozen=True)
class SecretRef:
    scheme: str
    name: str

    @classmethod
    def parse(cls, text: str) -> SecretRef:
        match = _REF.match(text)
        if not match:
            raise ValidationError(
                "invalid secret reference", ["must look like env:NAME or keychain:NAME"]
            )
        return cls(match.group(1), match.group(2))

    def __str__(self) -> str:
        return f"{self.scheme}:{self.name}"

    def to_document(self) -> dict[str, str]:
        return {"secret_ref": str(self)}


def resolve(ref: SecretRef, environ: Mapping[str, str] | None = None) -> str:
    """Return the secret's value. Only `env:` references resolve for now; keychain support comes later."""
    if ref.scheme == "env":
        source = os.environ if environ is None else environ
        value = source.get(ref.name)
        if value is None:
            raise SecretError(f"environment variable {ref.name} is not set")
        return value
    raise SecretError(f"{ref.scheme}: references are not supported yet ({ref})")
