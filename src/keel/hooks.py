"""Hooks: an event runs an approved action. This is the one view of them, whatever the event comes from (Keel's own,
Claude Code's `claude:<event>`, another action finishing), and Claude Code's side of it.

The actions, their approval and the running of them are `keel.actions`. Here: the table of hooks with its counts, a
test run that only says what would run, the kill switch for this machine, the answer to a Claude Code hook in Claude
Code's format, and the entries in the project's `.claude/settings.json` that make Claude Code call Keel.

The command Claude Code runs is `<python> -P -m keel.hookfast claude <event> || exit 0`, written to the project's
`.claude/settings.local.json` (approvals are this machine's, so the wiring is too). It fails open: an error, a timeout,
a missing workspace or a Keel that has moved means silence, never a blocked session. Blocking is said in the JSON, never
by exit code. `-P` keeps the project's own files from being imported in Keel's place."""

from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from keel import actions
from keel.errors import ConflictError, ValidationError
from keel.hookfast import PAUSE_FILE, index_path, index_stamp, tool_facts
from keel.projectkey import user_dir

SLOW_MS = 1000
SETTINGS = Path(".claude") / "settings.local.json"
SHARED = Path(".claude") / "settings.json"  # committed: an entry of Keel's found there is moved
CLAUDE_NAMES = {
    "session_start": "SessionStart",
    "pre_tool_use": "PreToolUse",
    "post_tool_use": "PostToolUse",
    "prompt_submit": "UserPromptSubmit",
    "stop": "Stop",
    "notification": "Notification",
}
CONTEXT_EVENTS = ("session_start", "pre_tool_use", "post_tool_use", "prompt_submit")
KEEL_EVENTS = ("before_move", "after_move", "after_add", "after_update", "session_start")
MAX_TIMEOUT = 600  # Claude Code's own default for a command hook
_OURS = re.compile(r"(?:keel hooks|.+ -m keel\.hookfast) claude [a-z_]+ \|\| exit 0")
_PLAIN = re.compile(r"[A-Za-z0-9_]+")


def command(event: str) -> str:
    """What Claude Code runs for one event. This shape is how Keel knows its own entries."""
    python = shlex.quote(Path(sys.executable).as_posix())
    return f"{python} -P -m keel.hookfast claude {event} || exit 0"


# -- the kill switch -----------------------------------------------------------------------------------------------


def _pause_path() -> Path:
    return user_dir() / PAUSE_FILE


def paused() -> bool:
    return _pause_path().exists()


def _paused_by_person() -> bool:
    try:
        document = json.loads(_pause_path().read_text(encoding="utf-8"))
        return bool(document.get("person"))
    except (OSError, ValueError, AttributeError):
        return False


def pause(*, by: str, person: bool) -> None:
    """Stop every hook on this machine, in every project, until `resume`."""
    path = _pause_path()
    person = person or _paused_by_person()
    path.parent.mkdir(parents=True, exist_ok=True)
    at = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    path.write_text(json.dumps({"by": by, "person": person, "at": at}) + "\n", encoding="utf-8")


def resume(*, person: bool) -> bool:
    """Undo `pause`. False if nothing was paused. What a person paused, only a person resumes."""
    if not paused():
        return False
    if _paused_by_person() and not person:
        raise ConflictError("a person paused the hooks: only they resume them (keel hooks resume)")
    _pause_path().unlink(missing_ok=True)
    return True


# -- the table -----------------------------------------------------------------------------------------------------


def _row(event: str, row: actions.Listed, counts: Mapping[str, Any]) -> dict[str, Any]:
    action = row.action
    assert action is not None
    seen = counts.get(f"{event} {row.id}")
    seen = seen if isinstance(seen, dict) else {}
    fired = int(seen.get("fired", 0))
    return {
        "event": event,
        "action": row.id,
        "title": action.title,
        "status": row.status,
        "mode": action.mode if actions.can_block(event) else "advise",
        "match": list(action.match),
        "fired": fired,
        "blocked": int(seen.get("blocked", 0)),
        "failed": int(seen.get("failed", 0)),
        "average_ms": round(int(seen.get("ms", 0)) / fired) if fired else None,
    }


def table(root: Path) -> dict[str, Any]:
    """Every hook: one row per event and action, and whether this machine has them paused."""
    counts = actions.hook_counts(root)
    rows = [
        _row(event, row, counts)
        for row in actions.listing(root)
        if row.action is not None
        for event in row.action.on
    ]
    return {"paused": paused(), "rows": sorted(rows, key=lambda r: (r["event"], r["action"]))}


def slow(root: Path) -> list[dict[str, Any]]:
    """The hooks that average over about a second, for the doctor to warn about."""
    return [
        {k: r[k] for k in ("event", "action", "average_ms", "fired")}
        for r in table(root)["rows"]
        if r["average_ms"] is not None and r["average_ms"] > SLOW_MS
    ]


# -- a test run ----------------------------------------------------------------------------------------------------


def _sample(root: Path, event: str) -> dict[str, Any]:
    project = actions.project_of(root)
    if event in actions.TOOL_EVENTS:
        return {"tool": "Edit", "path": str(project / "example.py"), "relative_path": "example.py"}
    if event in ("before_move", "after_move"):
        return {
            "collection": "todos",
            "id": "sample",
            "from": "open",
            "to": "in-progress",
            "project": project.name,
        }
    if event in ("after_add", "after_update"):
        return {"collection": "todos", "id": "sample"}
    if event.startswith(actions.AFTER_ACTION):
        return {"id": event.removeprefix(actions.AFTER_ACTION), "output": {}}
    return {}


def events() -> list[str]:
    """The event names, `after_action:<id>` aside."""
    return [*KEEL_EVENTS, *(actions.CLAUDE + e for e in actions.CLAUDE_EVENTS)]


def dry_run(root: Path, event: str, given: Mapping[str, str] | None = None) -> dict[str, Any]:
    """What would run for a sample `event` (with `given` laid over the sample). Nothing is run or written."""
    if event not in events() and not event.startswith(actions.AFTER_ACTION):
        raise ValidationError(
            f"there is no event {event!r}: {', '.join(events())} or after_action:<id>"
        )
    sample = {**_sample(root, event), **(given or {})}
    if given and "path" in given:
        facts = tool_facts(root, {"tool_input": {"file_path": given["path"]}})
        sample["relative_path"] = facts["relative_path"]
    found: list[dict[str, Any]] = []
    for row in actions.listing(root):
        action = row.action
        if action is None or event not in action.on:
            continue
        why: str | None = None
        if row.status != "approved":
            why = {"off": "switched off", "changed": "changed since it was approved"}.get(
                row.status, "not approved"
            )
        elif not actions.hears(action, event, sample):
            why = "does not match: " + ", ".join(action.match)
        elif paused():
            why = "hooks are paused on this machine"
        found.append(
            {
                "action": row.id,
                "would_run": why is None,
                "why_not": why,
                "may_block": action.mode == "block" and actions.can_block(event),
            }
        )
    return {"event": event, "sample": sample, "actions": found}


# -- answering Claude Code -----------------------------------------------------------------------------------------


def _document(root: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Claude's JSON as an action gets it: the few things `match` tests, and the payload whole. All of it is data."""
    return {
        **tool_facts(root, payload),
        "stop_hook_active": bool(payload.get("stop_hook_active")),
        "payload": dict(payload),
    }


def claude_answer(root: Path, event: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Run the approved actions for one Claude Code event and put what they said in Claude Code's hook format. None
    means stay silent. A failing action is silent too."""
    if event not in CLAUDE_NAMES:
        return None
    outcomes = actions.dispatch(
        root, actions.CLAUDE + event, _document(root, payload), client="hook", cap=None
    )
    blocks = "\n".join(f"{o.action}: {o.reason or 'blocked'}" for o in outcomes if o.block)
    said = "\n".join(f"{o.action}: {o.message}" for o in outcomes if o.message and not o.block)
    if event == "pre_tool_use":
        specific: dict[str, Any] = {}
        if blocks:
            specific = {"permissionDecision": "deny", "permissionDecisionReason": blocks}
        if said:
            specific["additionalContext"] = said
        if not specific:
            return None
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **specific}}
    if blocks:  # stop and prompt_submit: nothing else can be blocked
        return {"decision": "block", "reason": "\n".join(filter(None, (blocks, said)))}
    if not said:
        return None
    if event in CONTEXT_EVENTS:
        specific = {"hookEventName": CLAUDE_NAMES[event], "additionalContext": said}
        return {"hookSpecificOutput": specific}
    # context at a stop would make Claude carry on, and a notification takes none: show the person instead
    return {"systemMessage": said}


# -- Claude Code's settings ----------------------------------------------------------------------------------------


def _wanted(root: Path) -> dict[str, dict[str, Any]]:
    """One group per Claude Code event that an approved action uses, by Claude Code's event name."""
    listening: dict[str, list[actions.Action]] = {}
    for row in actions.listing(root):
        if row.status != "approved" or row.action is None or row.action.script is None:
            continue
        for event in row.action.on:
            if event.startswith(actions.CLAUDE):
                listening.setdefault(event.removeprefix(actions.CLAUDE), []).append(row.action)
    wanted: dict[str, dict[str, Any]] = {}
    for event, name in CLAUDE_NAMES.items():
        found = listening.get(event)
        if not found:
            continue
        budget = min(sum(a.timeout for a in found), MAX_TIMEOUT - 10) + 10
        group: dict[str, Any] = {
            "hooks": [{"type": "command", "command": command(event), "timeout": budget}]
        }
        # a matcher saves starting Keel for tools no action asks about; only when every action names its tools
        tools: set[str] = set()
        for action in found:
            named = [m.partition("=")[2] for m in action.match if m.startswith("tool=")]
            names = named[0].split("|") if len(named) == 1 else []
            if not names or not all(_PLAIN.fullmatch(n) for n in names):
                tools = set()
                break
            tools.update(names)
        if tools:
            group = {"matcher": "|".join(sorted(tools)), **group}
        wanted[name] = group
    return wanted


def _ours(hook: Any) -> bool:
    return isinstance(hook, dict) and bool(_OURS.fullmatch(str(hook.get("command", ""))))


def _inner(group: Any) -> list[Any]:
    found = group.get("hooks") if isinstance(group, dict) else None
    return found if isinstance(found, list) else []


def write_index(root: Path) -> None:
    """Which events (and tools and files) any approved action wants, for the fast path (`keel.hookfast`). Only speed
    rests on it: what runs is decided again, from the approvals, when the rest of Keel is loaded."""
    path = index_path(root)
    stamp = index_stamp(root)  # before reading: a change while reading makes the index old
    events: dict[str, list[list[str]]] = {}
    for row in actions.listing(root):
        if row.status != "approved" or row.action is None or row.action.script is None:
            continue
        for event in row.action.on:
            if event.startswith(actions.CLAUDE):
                match = list(row.action.match)
                events.setdefault(event.removeprefix(actions.CLAUDE), []).append(match)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"stamp": stamp, "events": events}), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        pass  # without it every event loads Keel, which is only slower


def sync_claude(root: Path, project: Path | None = None) -> list[str]:
    """Make the project's `.claude/settings.local.json` call Keel for exactly the events approved actions use, and take
    Keel's entries out of the committed `.claude/settings.json`. Only Keel's own entries are touched."""
    project = project or actions.project_of(root)
    wanted = _wanted(root)
    done = _sync_file(project, SETTINGS, wanted) + _sync_file(project, SHARED, {})
    if wanted or done or index_path(root).exists():
        write_index(root)
    return done


def _sync_file(project: Path, name: Path, wanted: dict[str, dict[str, Any]]) -> list[str]:
    """One settings file made to hold exactly `wanted` of Keel's entries. A file that cannot be understood is left as
    it is, and said so."""
    path = project / name
    shown = name.as_posix()
    broken = [f"{shown}: not changed, Keel cannot read it; fix it by hand, then keel actions sync"]
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    except (OSError, UnicodeDecodeError):
        return broken if wanted else []
    if not wanted and "keel hooks claude" not in text and "keel.hookfast claude" not in text:
        return []
    try:
        settings = json.loads(text) if text.strip() else {}
    except ValueError:
        return broken
    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else None
    if not isinstance(hooks, dict):
        return broken
    done: list[str] = []
    for event in CLAUDE_NAMES.values():
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            return broken
        ours = [g for g in groups if any(_ours(h) for h in _inner(g))]
        want = wanted.get(event)
        if ours == ([want] if want else []):
            continue
        kept: list[Any] = []
        for group in groups:
            if group not in ours:
                kept.append(group)
                continue
            others = [h for h in _inner(group) if not _ours(h)]
            if others:
                kept.append({**group, "hooks": others})
        if want:
            kept.append(want)
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
        done.append(f"{shown}: {'wired' if want else 'removed'} the {event} hook")
    if not done:
        return []
    if hooks:
        settings["hooks"] = hooks
    else:
        settings.pop("hooks", None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.keel.tmp")
        temporary.write_text(
            json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        temporary.replace(path)
    except OSError:
        return broken
    return done
