"""Loads the JSON Schemas and validates documents against them.

The schemas in `spec/schemas` are the contract; this module only applies them. Error text is built from the
rule that failed and the path, never from the offending value, so a value placed in the wrong spot cannot
leak into a message or a log.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as SchemaError

from keel.errors import KeelError, ValidationError

KINDS = ("collection", "item", "config", "workflow", "tool", "connectors", "action")


@cache
def schema_dir() -> Path:
    """The packaged copy when installed, otherwise the repository's `spec/schemas` (development)."""
    packaged = Path(__file__).parent / "_spec" / "schemas"
    if packaged.is_dir():
        return packaged
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "spec" / "schemas"
        if candidate.is_dir():
            return candidate
    raise KeelError("the specification schemas were not found")


@cache
def mcp_dir() -> Path:
    """The tool specifications: the packaged copy when installed, otherwise the repository's `spec/mcp`."""
    packaged = Path(__file__).parent / "_spec" / "mcp"
    if packaged.is_dir():
        return packaged
    return schema_dir().parent / "mcp"


@cache
def validator(kind: str) -> Draft202012Validator:
    if kind not in KINDS:
        raise KeelError(f"unknown document kind: {kind}")
    schema: Any = json.loads((schema_dir() / f"{kind}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _describe(error: SchemaError) -> str:
    where = "/".join(str(part) for part in error.absolute_path) or "(document)"
    keyword = str(error.validator)
    expected = error.validator_value
    if keyword in {"required", "additionalProperties"}:
        return f"{where}: {error.message}"  # names a property, never a value
    if keyword == "enum":
        return f"{where}: must be one of {expected}"
    if keyword == "const":
        return f"{where}: must be {expected!r}"
    if keyword == "pattern":
        return f"{where}: does not match the required pattern {expected}"
    if keyword == "type":
        return f"{where}: must be of type {expected}"
    if keyword in {"oneOf", "anyOf"}:
        return f"{where}: must be text, a number, a list of text, or a secret_ref reference"
    return f"{where}: fails the {keyword} rule"


def validate_with(checker: Draft202012Validator, document: object, what: str) -> None:
    """Raise ValidationError (value-free text) when `document` fails `checker`."""
    errors = sorted(checker.iter_errors(document), key=lambda e: list(map(str, e.absolute_path)))
    if errors:
        raise ValidationError(f"invalid {what}", [_describe(e) for e in errors])


_VALID: set[tuple[str, str]] = set()  # (kind, document text) pairs already known to pass


def validate(kind: str, document: object) -> None:
    """Raise ValidationError when `document` does not satisfy the `kind` schema.

    A document that passed once passes again, so it is remembered by its content: checking is the slow part of
    reading a workspace (the same few hundred files, on every request), and most files do not change between reads.
    Only passes are remembered, and the key is the content, so an edited file is simply checked afresh."""
    try:
        key = (kind, json.dumps(document, sort_keys=True))
    except (TypeError, ValueError):
        validate_with(validator(kind), document, kind)
        return
    if key in _VALID:
        return
    validate_with(validator(kind), document, kind)
    if len(_VALID) > 20000:
        _VALID.clear()
    _VALID.add(key)
