"""Errors raised by Keel. Messages never contain a field value, so a secret cannot leak through one."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


class KeelError(Exception):
    """Base class for every error Keel raises on purpose.

    Besides its message, an error has a short `code` a program can branch on (`not_found`, `invalid`, `conflict`,
    or a specific one such as `move_not_allowed`, `rule_failed`, `claimed`) and a `detail` dictionary with what
    fixes it (the allowed states, who holds a claim). Both hold ids and names only, never a field value."""

    code = "error"

    def __init__(
        self, message: str = "", *, code: str | None = None, detail: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.detail: dict[str, Any] = dict(detail or {})


class ValidationError(KeelError):
    """A document does not satisfy the specification or the collection it belongs to."""

    code = "invalid"

    def __init__(
        self,
        message: str,
        problems: Sequence[str] = (),
        *,
        code: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        self.problems = list(problems)
        joined = "; ".join(self.problems)
        super().__init__(f"{message}: {joined}" if joined else message, code=code, detail=detail)


class NotFoundError(KeelError):
    """A workspace, collection or item does not exist."""

    code = "not_found"


class ConflictError(KeelError):
    """The change would clash with something that already exists, or would break a relation."""

    code = "conflict"


class SecretError(KeelError):
    """A secret reference cannot be resolved. The message names the reference, never a value."""

    code = "secret"
