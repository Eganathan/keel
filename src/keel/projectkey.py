"""The few things the per-tool-call hook needs, with nothing imported beyond the standard library.

A hook that runs after every tool call must start in tens of milliseconds, so it cannot import the schema checker and
the connectors (about 170 ms). Anything both it and `keel.notify` need lives here: where the machine's Keel folder is,
how a project is named, and starting or stopping the small background poller."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
from pathlib import Path

STATE = "telegram"


def user_dir() -> Path:
    """The machine-wide Keel folder: `$KEEL_HOME`, or `~/.config/keel`."""
    configured = os.environ.get("KEEL_HOME")
    return Path(configured) if configured else Path.home() / ".config" / "keel"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


def project_of(cwd: str) -> str:
    """The project's name: the folder that holds its `.keel` (looking upward), else the folder itself."""
    start = Path(cwd).resolve()
    for folder in (start, *start.parents):
        if (folder / ".keel" / "keel.config.json").is_file():
            return folder.name
    return start.name


def state_path(home: Path, *parts: str) -> Path:
    return home.joinpath(STATE, *parts)


def typing_file(home: Path, key: str) -> Path:
    """Exists while a poller runs for the project; holds its process id. Removing it tells the poller to end."""
    return state_path(home, "typing", f"{key}.pid")


def progress_file(home: Path, key: str) -> Path:
    """What the progress message shows: the steps counted so far and the tool just used. Cleared with the poller."""
    return state_path(home, "progress", f"{key}.json")


def stop_companion(home: Path, key: str) -> None:
    typing_file(home, key).unlink(missing_ok=True)
    progress_file(home, key).unlink(missing_ok=True)  # the next turn counts from nothing


def start_companion(home: Path, key: str) -> None:
    """Start the background poller for a project (it shows typing and receives messages while Claude works)."""
    stop_companion(home, key)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        process = subprocess.Popen(  # noqa: S603 - our own module, fixed arguments
            [sys.executable, "-m", "keel", "hook", "typing"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env={**os.environ, "KEEL_HOME": str(home), "KEEL_TYPING_KEY": key},
        )
        path = typing_file(home, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{process.pid}\n", encoding="utf-8")
