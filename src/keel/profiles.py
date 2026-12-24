"""Settings for a folder on this machine: which Claude account, memory and variables its work uses.

Kept in ~/.config/keel/profiles.json ($KEEL_PROFILES), outside every workspace, so a cloned repository cannot choose
them. They are applied before any command runs, by the folder of the workspace the command is for."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from keel.errors import KeelError, ValidationError

NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
SECRETIVE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|WEBHOOK")


@dataclass(frozen=True)
class Profile:
    name: str
    folder: Path
    env: dict[str, str | None]  # None: the variable is unset


def path() -> Path:
    # not under $KEEL_HOME: a profile may change that
    given = os.environ.get("KEEL_PROFILES")
    return Path(given) if given else Path.home() / ".config" / "keel" / "profiles.json"


def load() -> list[Profile]:
    try:
        saved = json.loads(path().read_text(encoding="utf-8"))["profiles"]
        return [Profile(p["name"], Path(p["folder"]), dict(p["env"])) for p in saved]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise KeelError(
            f"{path()} cannot be read ({type(error).__name__}); fix or remove it"
        ) from None


def _save(profiles: list[Profile]) -> None:
    saved = [{"name": p.name, "folder": str(p.folder), "env": p.env} for p in profiles]
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_text(json.dumps({"profiles": saved}, indent=2) + "\n", encoding="utf-8")


def add(name: str, folder: Path, sets: list[str], unsets: list[str]) -> Profile:
    """A new profile, or the one of this name replaced."""
    env: dict[str, str | None] = {}
    for pair in sets:
        key, separator, value = pair.partition("=")
        if not separator or not NAME.fullmatch(key):
            raise ValidationError(f"--set takes NAME=value, a name in capitals: {key}")
        if SECRETIVE.search(key):
            raise ValidationError(
                f"{key} looks like a secret: set a variable that names a file instead"
            )
        env[key] = value
    for key in unsets:
        if not NAME.fullmatch(key):
            raise ValidationError(f"--unset takes a name in capitals: {key}")
        env[key] = None
    if not folder.expanduser().is_dir():
        raise ValidationError(f"{folder} is not a folder")
    made = Profile(name, folder.expanduser().resolve(), env)
    _save([*(p for p in load() if p.name != name), made])
    return made


def remove(name: str) -> bool:
    profiles = load()
    kept = [p for p in profiles if p.name != name]
    if len(kept) != len(profiles):
        _save(kept)
    return len(kept) != len(profiles)


def for_folder(folder: Path) -> Profile | None:
    """The profile of the nearest folder at or above this one."""
    here = folder.expanduser().resolve()
    inside = [p for p in load() if p.folder == here or p.folder in here.parents]
    return max(inside, key=lambda p: len(p.folder.parts), default=None)


def environment(profile: Profile | None, base: Mapping[str, str]) -> dict[str, str]:
    env = dict(base)
    for key, value in (profile.env if profile else {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = os.path.expanduser(value)
    return env


def apply(folder: Path) -> Profile | None:
    """Give this process the folder's settings; every program it starts inherits them."""
    profile = for_folder(folder)
    if profile:
        env = environment(profile, os.environ)
        for key in profile.env:
            if key in env:
                os.environ[key] = env[key]
            else:
                os.environ.pop(key, None)
    return profile
