"""Automatic capture: record finished work for an agent that did not record it.

An agent that fixes a bug and stops often leaves the workspace empty. Asking it to remember costs it turns and
does not work reliably (see docs/natural-use.md), so when it stops Keel looks at signals that already exist: the
files that changed, the first prompt of the session and the agent's last reply. If files changed and nothing was
recorded since, it records one todo (moved to done) and one changelog row. One session keeps one record, which
follows the work if the session goes on. It never blocks the agent and never raises.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from keel.errors import KeelError
from keel.ids import slug
from keel.scrub import looks_like_secret
from keel.store import Workspace
from keel.tools import Toolbox

TODOS, CHANGELOG = "todos", "changelog"
# What an agent setup writes or reads is not work: skip these paths when looking for changed files.
_NOT_WORK = (
    ".keel/",
    ".claude/",
    ".mcp.json",
    "AGENTS.md",
    "CLAUDE.md",
    "__pycache__",
    ".pytest_cache",
)
_FALLBACK_TITLE = "Work in this session"


def git_changed(project: Path) -> list[Path]:
    """Files git reports as changed or new in `project`, minus Keel's and the agent's own setup files."""
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names = [line[3:].strip().strip('"') for line in out.splitlines() if len(line) > 3]
    return [project / n for n in names if not any(skip in n for skip in _NOT_WORK)]


def _newest(paths: list[Path]) -> float:
    times = []
    for path in paths:
        try:
            times.append(path.stat().st_mtime)
        except OSError:
            continue  # deleted files count for nothing; git still lists them
    return max(times, default=0.0)


def _last_keel_write(workspace: Workspace) -> float:
    return _newest(list((workspace.root / "collections").glob("*/items/*.json")))


_SMALL_TALK = re.compile(
    r"(hi|hello|hey|yes|no|ok|okay|sure|thanks?|thank you|continue|resume|go ahead|proceed)\b", re.I
)


def _is_work(said: str) -> bool:
    """False for a greeting or a nod: a short message that starts like one says nothing about the work."""
    return len(said.split()) > 7 or (len(said.split()) > 1 and not _SMALL_TALK.match(said))


def _first_prompt(transcript: str) -> str:
    """The first thing the person typed that names some work, or ''. Read from the transcript Claude Code keeps."""
    try:
        for line in Path(transcript).read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if entry.get("type") != "user":
                continue
            content = entry["message"]["content"]
            if isinstance(content, list):
                content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
            content = " ".join(str(content).split())
            if content and not content.startswith("<") and _is_work(content):
                return content
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ""


def _title(event: dict[str, Any], reply: str) -> str:
    text = _first_prompt(str(event.get("transcript_path") or ""))
    if not text and reply:
        text = re.split(r"(?<=[.!?])\s", reply, maxsplit=1)[0]
    text = text or _FALLBACK_TITLE
    return text if len(text) <= 80 else text[:79].rstrip() + "…"


def _describe(project: Path, files: list[Path], reply: str) -> str:
    names = []
    for path in files[:8]:
        try:
            names.append(path.relative_to(project).as_posix())
        except ValueError:
            names.append(path.name)
    more = f" and {len(files) - 8} more" if len(files) > 8 else ""
    said = f" {reply[:240]}" if reply and not looks_like_secret(reply) else ""
    return f"Changed: {', '.join(names)}{more}.{said}"


def _enabled(workspace: Workspace) -> bool:
    return workspace.capture == "on" and os.environ.get("KEEL_CAPTURE", "").lower() != "off"


def record_stop(
    workspace: Workspace,
    project: Path,
    event: dict[str, Any],
    *,
    changed: Callable[[Path], list[Path]] = git_changed,
) -> dict[str, str] | None:
    """Record the work of a session that just stopped. Returns what was recorded (`todo`, and `changelog` when the
    workspace has one), or None when there was nothing to do. Never raises."""
    try:
        return _record(workspace, project, event, changed)
    except (KeelError, OSError, ValueError, KeyError, TypeError):
        return None


def _record(
    workspace: Workspace,
    project: Path,
    event: dict[str, Any],
    changed: Callable[[Path], list[Path]],
) -> dict[str, str] | None:
    if not _enabled(workspace) or event.get("stop_hook_active"):
        return None
    have = {c.id for c in workspace.list_collections(skip_invalid=True)}
    if TODOS not in have:
        return None
    files = changed(project)
    if not files or _last_keel_write(workspace) >= _newest(files):
        return None  # nothing changed, or whatever changed was recorded after it
    reply = " ".join(str(event.get("last_assistant_message") or "").split())
    description = _describe(project, files, reply)
    session = re.sub(r"[^a-z0-9]", "", str(event.get("session_id") or "").lower())[:6] or "x"
    box = Toolbox(workspace, client="hook")
    existing = next(
        (
            i
            for i in workspace.list_items(TODOS)
            if i.id.endswith(f"-{session}") and i.id != session
        ),
        None,
    )
    if existing is not None:  # the session went on: the one record follows the work
        todo_id = existing.id
        box.call("update_item", {"collection": TODOS, "id": todo_id, "description": description})
        if CHANGELOG in have and any(i.id == todo_id for i in workspace.list_items(CHANGELOG)):
            box.call(
                "update_item", {"collection": CHANGELOG, "id": todo_id, "description": description}
            )
        return {"todo": todo_id}
    title = _title(event, reply)
    todo_id = f"{slug(title, 40)}-{session}"
    box.call(
        "add_item",
        {"collection": TODOS, "id": todo_id, "title": title, "description": description},
    )
    recorded = {"todo": todo_id}
    if CHANGELOG in have:  # first: a workflow may need the changelog row before the todo can finish
        box.call(
            "add_item",
            {
                "collection": CHANGELOG,
                "id": todo_id,
                "title": title,
                "description": description,
                "fields": {"todo": todo_id},
            },
        )
        recorded["changelog"] = todo_id
    with contextlib.suppress(
        KeelError
    ):  # a rule held it back: the todo is recorded and stays visible
        box.call(
            "move_item", {"collection": TODOS, "id": todo_id, "to_state": "done", "through": True}
        )
    return recorded
