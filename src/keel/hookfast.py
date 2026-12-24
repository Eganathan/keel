"""The hook that runs after every tool call, and when a prompt is submitted: as small and quick as it can be.

It reads Claude Code's JSON, looks for what is waiting for this project (a message from the phone, or a /stop) in the
machine's Keel folder, and exits at once when there is nothing. Only when something is waiting does it load the rest of
Keel (`keel.notify`) to hand it over. At a prompt it starts the background poller. It never raises and never blocks.

Run as `python -m keel.hookfast`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from keel import profiles
from keel.projectkey import (
    progress_file,
    project_of,
    slug,
    start_companion,
    state_path,
    typing_file,
    user_dir,
)


def _config(home: Path) -> dict[str, Any] | None:
    try:
        document = json.loads((home / "telegram.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def _waiting(home: Path, key: str) -> bool:
    for name in ("inbox", "control"):
        try:
            if state_path(home, name, f"{key}.jsonl").stat().st_size > 0:
                return True
        except OSError:
            continue
    return False


def _count_step(home: Path, key: str, tool: str) -> None:
    """One more step for the progress message, but only while a poller runs for this project (otherwise no file)."""
    if not typing_file(home, key).exists():
        return
    path = progress_file(home, key)
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    steps = int(seen.get("steps", 0)) + 1 if isinstance(seen, dict) else 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"steps": steps, "tool": tool[:40]}), encoding="utf-8")


def _alive_session(home: Path, key: str, session: str, start: bool) -> None:
    """A sign of life for Unattended mode (see `keel.unattended`): a silent session ends. A prompt lists the session."""
    if not session or not all(c.isalnum() or c in "._-" for c in session):
        return
    path = home / "unattended" / "seen" / f"{session}.json"
    if path.exists():
        path.touch()
    elif start:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"project": key}), encoding="utf-8")


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        payload = payload if isinstance(payload, dict) else {}
        cwd = str(payload.get("cwd") or Path.cwd())
        profiles.apply(
            Path(cwd)
        )  # before the Keel folder is chosen: unreadable settings end the hook here
        home = user_dir()
        config = _config(home)
        if (
            config is None
            or not config.get("midturn", True)
            or state_path(home, "paused").exists()
            or str(Path(cwd).resolve()) in (config.get("muted") or [])
        ):
            return 0
        key = slug(project_of(cwd))
        event = payload.get("hook_event_name")
        _alive_session(home, key, str(payload.get("session_id") or ""), event == "UserPromptSubmit")
        if event == "UserPromptSubmit":
            start_companion(home, key)
        elif event == "PostToolUse":
            _count_step(home, key, str(payload.get("tool_name") or ""))
        if event == "PostToolUse" and _waiting(home, key):
            from keel import notify  # something to hand over: now the rest of Keel is worth loading

            out = notify.deliver_midturn(payload, home)
            if out:
                print(json.dumps(out))
    except Exception:  # noqa: BLE001 - a hook after every tool call must never get in the way
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
