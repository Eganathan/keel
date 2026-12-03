"""Errors raised by Keel. Messages never contain a field value, so a secret cannot leak through one."""

from __future__ import annotations

from collections.abc import Sequence


class KeelError(Exception):
    """Base class for every error Keel raises on purpose."""


class ValidationError(KeelError):
    """A document does not satisfy the specification or the collection it belongs to."""

    def __init__(self, message: str, problems: Sequence[str] = ()) -> None:
        self.problems = list(problems)
        detail = "; ".join(self.problems)
        super().__init__(f"{message}: {detail}" if detail else message)


class NotFoundError(KeelError):
    """A workspace, collection or item does not exist."""


class ConflictError(KeelError):
    """The change would clash with something that already exists, or would break a relation."""


class SecretError(KeelError):
    """A secret reference cannot be resolved. The message names the reference, never a value."""
