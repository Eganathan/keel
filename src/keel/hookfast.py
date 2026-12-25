"""The hook that runs after every tool call, and when a prompt is submitted: as small and quick as it can be.

It reads Claude Code's JSON, looks for what is waiting for this project (a message from the phone, or a /stop) in the
machine's Keel folder, and exits at once when there is nothing. Only when something is waiting does it load the rest of
Keel (`keel.notify`) to hand it over. At a prompt it starts the background poller. It never raises and never blocks.

Run as `python -m keel.hookfast`.

With `claude <event>` it is the hook of the user's own actions (`keel.hooks`), which Claude Code may run before and after
every tool call: a small index, written when the hooks are wired, says whether any action could want this event, and
the rest of Keel is loaded only when one might."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import sys
from collections.abc import Mapping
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


# -- hooks of the user's own actions -------------------------------------------------------------------------------

PAUSE_FILE = "hooks-paused.json"  # in the machine's Keel folder: `keel hooks pause`
MAX_PAYLOAD = 5_000_000  # characters of Claude's JSON ever read


def workspace_above(start: str) -> Path | None:
    """What `keel.store.find_workspace` finds, without loading the store (a test keeps the two alike)."""
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        for candidate in (folder, folder / ".keel"):
            if (candidate / "keel.config.json").is_file():
                return candidate
    return None


def tool_facts(root: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """The tool and file of Claude's JSON: what `match` may test. The file also relative to the project."""
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
    path = path if isinstance(path, str) and path else None
    relative = None
    if path:
        project = root.parent if root.name == ".keel" else root
        try:
            relative = (project / path).resolve().relative_to(project.resolve()).as_posix()
        except (OSError, ValueError):
            relative = path
    return {"tool": payload.get("tool_name"), "path": path, "relative_path": relative}


def tool_condition(condition: str, facts: Mapping[str, Any]) -> bool:
    """One `tool=Edit|Write` or `path=src/*.py` of an action's `match`."""
    key, _, wanted = condition.partition("=")
    names = ("tool",) if key == "tool" else ("path", "relative_path")
    values = [str(facts[n]) for n in names if facts.get(n)]
    return any(fnmatch.fnmatchcase(v, p) for v in values for p in wanted.split("|"))


def index_path(root: Path) -> Path:
    """In the machine's own Keel folder, never in the workspace: a repository must not bring one."""
    name = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:24]
    return user_dir() / "hooks-index" / f"{name}.json"


def index_stamp(root: Path) -> list[list[int]]:
    """Changes whenever an approval, a switch or an action's file does, so an old index is never believed."""
    found: list[list[int]] = []
    for path in (root / "local" / "actions.json", root / "local" / "switches.json"):
        try:
            info = path.stat()
            found.append([info.st_mtime_ns, info.st_size])
        except OSError:
            found.append([0, 0])
    count = newest = size = 0
    for folder, _, files in os.walk(root / "actions"):
        for name in files:
            try:
                info = os.stat(os.path.join(folder, name))
            except OSError:
                continue
            count, newest, size = count + 1, max(newest, info.st_mtime_ns), size + info.st_size
    found.append([count, newest, size])
    return found


def _may_be_wanted(root: Path, event: str, payload: Mapping[str, Any]) -> bool | None:
    """False: no action wants this event. True: one may. None: the index is missing or old."""
    try:
        document = json.loads(index_path(root).read_text(encoding="utf-8"))
        if document["stamp"] != index_stamp(root):
            return None
        filters = document["events"].get(event, [])
        if not filters:
            return False
        facts = tool_facts(root, payload)
        return any(all(tool_condition(c, facts) for c in match) for match in filters)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def claude(event: str, workspace: str | None = None) -> int:
    """Claude Code's JSON on stdin, the answer on stdout. Anything wrong is silence and success: a hook of Keel's must
    never get in Claude's way."""
    try:
        payload = json.loads(sys.stdin.read(MAX_PAYLOAD) or "{}")
        if not isinstance(payload, dict) or os.environ.get("KEEL_PLUGIN"):
            return 0
        cwd = os.environ.get("CLAUDE_PROJECT_DIR") or str(payload.get("cwd") or Path.cwd())
        profiles.apply(Path(cwd))  # before the Keel folder is chosen
        if (user_dir() / PAUSE_FILE).exists():
            return 0
        root = workspace_above(workspace or os.environ.get("KEEL_WORKSPACE") or cwd)
        if root is None:
            return 0
        wanted = _may_be_wanted(root, event, payload)
        if wanted is False:
            return 0
        from keel import hooks  # now the rest of Keel is worth loading

        if wanted is None:
            hooks.write_index(root)
        answer = hooks.claude_answer(root, event, payload)
        if answer:
            print(json.dumps(answer))
    except Exception:  # noqa: BLE001 - nothing may escape into Claude Code
        return 0
    return 0


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if given[:1] == ["claude"]:
        return claude(given[1] if len(given) > 1 else "")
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
