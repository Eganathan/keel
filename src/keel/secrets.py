"""Secret references. A secret is never stored: only `env:NAME` or `keychain:NAME` is.

Resolving happens inside the core, at the moment a tool needs the value, and the value is never returned to
callers that talk to a model. Everything that shows an item shows MASK in place of a reference's value.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from keel import pai
from keel.errors import SecretError, ValidationError

MASK = "••••"
SERVICE = "keel"  # every entry Keel reads from the OS keychain lives under this service name
KEYCHAIN_TIMEOUT = 20  # seconds: a keychain may show an unlock dialog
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


def _run(command: list[str]) -> str | None:
    """Standard output of `command`, or None if it fails, is missing or times out. Never shows errors."""
    try:
        done = subprocess.run(  # noqa: S603 - a fixed command with the entry name as an argument
            command,
            capture_output=True,
            text=True,
            timeout=KEYCHAIN_TIMEOUT,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _keychain_command(name: str, *, reveal: bool) -> list[str] | None:
    """The OS command that looks `name` up, or None on a system with no supported keychain.

    macOS: `security`. Without `-w` it only reports that the entry exists, so checking never asks for access.
    Linux: `secret-tool` (libsecret). It has no metadata-only mode, so checking reads the value.
    """
    if sys.platform == "darwin":
        command = ["security", "find-generic-password", "-s", SERVICE, "-a", name]
        return command + ["-w"] if reveal else command
    if sys.platform.startswith("linux") and shutil.which("secret-tool"):
        return ["secret-tool", "lookup", "service", SERVICE, "account", name]
    return None


def keychain_supported() -> bool:
    """Whether this system has a keychain Keel can read (macOS, or Linux with `secret-tool`)."""
    return _keychain_command("x", reveal=False) is not None


def keychain_has(name: str) -> bool:
    """Whether the keychain has an entry for `name`. Does not return the value."""
    command = _keychain_command(name, reveal=False)
    return command is not None and _run(command) is not None


def _keychain_get(ref: SecretRef) -> str:
    command = _keychain_command(ref.name, reveal=True)
    if command is None:
        raise SecretError(f"no keychain command on this system ({ref})")
    out = _run(command)
    if out is None or not out.strip():
        raise SecretError(
            f"{ref} was not found in the keychain (add it under service name {SERVICE})"
        )
    return out.rstrip("\n")


def resolve(ref: SecretRef, environ: Mapping[str, str] | None = None) -> str:
    """Return the secret's value: from the environment for `env:`, from the OS keychain for `keychain:`."""
    if ref.scheme == "env":
        source = pai.environment() if environ is None else environ
        value = source.get(ref.name)
        if value is None:
            raise SecretError(f"environment variable {ref.name} is not set")
        return value
    return _keychain_get(ref)
