"""`keel usage`: how the work with agents actually goes, counted by code from Claude Code's own transcripts.

Nothing is added to a session and no model writes anything. Each session becomes a few numbers (turns, tokens, tool
calls and failures, context compactions, files read again, interruptions, questions) kept by month in the workspace's
`usage/`, so they outlive the transcripts. Only counts, tool names and project names are kept: never a message, a
command or a file's contents."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from keel import guard
from keel.projects import project_dir, project_paths
from keel.store import Workspace

VERSION = 1
NUMBERS = (
    "prompts",
    "turns",
    "minutes",
    "output_tokens",
    "input_tokens",
    "cached_tokens",
    "compactions",
    "interrupts",
    "midturn_messages",
    "questions",
    "reads",
    "rereads",
)
GROUPS = ("tools", "failures", "refused")
OTHER = "command-center"


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _encoded(folder: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def transcripts(root: Path, config: Path) -> Iterable[tuple[str, list[Path]]]:
    """(session id, its files) for every session run in this folder or one under it, helpers included."""
    name = _encoded(root)
    base = config / "projects"
    if not base.is_dir():
        return
    for folder in sorted(base.iterdir()):
        if folder.name != name and not folder.name.startswith(name + "-"):
            continue
        for main in sorted(folder.glob("*.jsonl")):
            helpers = sorted((folder / main.stem).rglob("*.jsonl"))
            yield main.stem, [main, *helpers]


def _lines(path: Path) -> Iterable[dict[str, Any]]:
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def _from_a_person(row: dict[str, Any], text: str) -> bool:
    """Typed by the owner, not a task notification, a command's output or another agent's message."""
    origin = row.get("origin")
    if isinstance(origin, dict):
        return origin.get("kind") == "human"
    return not text.startswith(("<", "["))  # older transcripts do not say who sent it


def measure(files: list[Path], projects: dict[str, Path]) -> dict[str, Any] | None:
    """One session as numbers. `projects` maps a project's name to its folder. None for an empty session."""
    numbers: Counter[str] = Counter()
    groups: dict[str, Counter[str]] = {g: Counter() for g in GROUPS}
    seen_messages: set[str] = set()
    calls: dict[str, str] = {}
    read: set[str] = set()
    started = cwd = model = ""
    spent_ms = 0.0
    for index, path in enumerate(files):
        for row in _lines(path):
            started = started or str(row.get("timestamp") or "")
            cwd = cwd or str(row.get("cwd") or "")
            kind, message = row.get("type"), row.get("message")
            if kind == "system":
                numbers["compactions"] += row.get("subtype") == "compact_boundary"
                spent_ms += float(row.get("durationMs") or 0)
            if kind == "attachment":
                extra = row.get("attachment") or {}
                if extra.get("type") == "queued_command" and index == 0:
                    numbers["midturn_messages"] += _from_a_person(extra, str(extra.get("prompt")))
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            blocks = content if isinstance(content, list) else []
            if kind == "assistant":
                key = str(message.get("id") or row.get("uuid"))
                if key not in seen_messages:  # one answer is written as several lines
                    seen_messages.add(key)
                    model = str(message.get("model") or model)
                    used = message.get("usage") or {}
                    numbers["output_tokens"] += int(used.get("output_tokens") or 0)
                    numbers["input_tokens"] += int(used.get("input_tokens") or 0) + int(
                        used.get("cache_creation_input_tokens") or 0
                    )
                    numbers["cached_tokens"] += int(used.get("cache_read_input_tokens") or 0)
                    numbers["turns"] += 1
                for block in blocks:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    name = str(block.get("name"))
                    calls[str(block.get("id"))] = name
                    groups["tools"][name] += 1
                    numbers["questions"] += name == "AskUserQuestion"
                    target = (block.get("input") or {}).get("file_path")
                    if name == "Read" and target:
                        numbers["reads"] += 1
                        numbers["rereads"] += target in read
                        read.add(target)
            elif kind == "user":
                texts = [content] if isinstance(content, str) else []
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_result" and block.get("is_error"):
                        name = calls.get(str(block.get("tool_use_id")), "?")
                        groups["failures"][name] += 1
                        said = json.dumps(block.get("content"))
                        for rule in set(re.findall(r"keel guard (G\d)", said)):
                            groups["refused"][rule] += 1
                    elif block.get("type") == "text":
                        texts.append(str(block.get("text")))
                if any(t.startswith("[Request interrupted") for t in texts):
                    numbers["interrupts"] += 1
                elif (
                    index == 0 and texts and not (row.get("isMeta") or row.get("isCompactSummary"))
                ):
                    numbers["prompts"] += _from_a_person(row, texts[0])
    if not numbers["turns"]:
        return None
    numbers["minutes"] = round(spent_ms / 60000)
    here = Path(cwd) if cwd else None
    inside = [
        (len(str(folder)), name)
        for name, folder in projects.items()
        if here and (here == folder or folder in here.parents)
    ]
    return {
        "day": started[:10],
        "project": max(inside)[1] if inside else OTHER,
        "model": model,
        **{n: numbers[n] for n in NUMBERS},
        **{g: dict(groups[g]) for g in GROUPS},
    }


# -- keeping it ------------------------------------------------------------------------------------------------------


def month_path(root: Path, month: str) -> Path:
    return root / "usage" / f"{month}.json"


def load_month(root: Path, month: str) -> dict[str, Any]:
    try:
        document = json.loads(month_path(root, month).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": VERSION, "reviewed": False, "sessions": {}}
    return document  # type: ignore[no-any-return]


def months(root: Path) -> list[str]:
    return sorted(p.stem for p in (root / "usage").glob("????-??.json"))


def _write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    draft.replace(path)


def collect(workspace: Workspace, config: Path | None = None) -> int:
    """Count the sessions that are new or have grown since last time. Returns how many."""
    root = workspace.root
    base = project_dir(workspace).resolve()
    projects = {name: base / folder for name, folder in project_paths(workspace).items()}
    seen_path = root / "local" / "usage-seen.json"
    try:
        seen: dict[str, int] = json.loads(seen_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    changed: dict[str, dict[str, Any]] = {}
    count = 0
    for session, files in transcripts(base, config or claude_dir()):
        size = sum(f.stat().st_size for f in files)
        if seen.get(session) == size:
            continue
        seen[session] = size
        row = measure(files, projects)
        if row is None or not row["day"]:
            continue
        month = row["day"][:7]
        document = changed.setdefault(month, load_month(root, month))
        document["sessions"][session] = row
        count += 1
    for month, document in changed.items():
        _write(month_path(root, month), document)
    _write(seen_path, seen)
    return count


# -- reading it -------------------------------------------------------------------------------------------------------


def total(sessions: Iterable[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {n: 0 for n in NUMBERS} | {g: Counter() for g in GROUPS} | {"sessions": 0}
    for row in sessions:
        out["sessions"] += 1
        for n in NUMBERS:
            out[n] += row.get(n, 0)
        for g in GROUPS:
            out[g].update(row.get(g, {}))
    return out


def findings(t: dict[str, Any]) -> list[str]:
    """What looks worth changing, by plain thresholds. Each says the number it came from."""
    out: list[str] = []
    calls, failed = sum(t["tools"].values()), sum(t["failures"].values())
    if calls and failed / calls > 0.05:
        worst = ", ".join(f"{n} {c}" for n, c in t["failures"].most_common(3))
        out.append(f"{failed} of {calls} tool calls failed ({failed * 100 // calls}%): {worst}.")
    if t["reads"] and t["rereads"] / t["reads"] > 0.2:
        out.append(
            f"{t['rereads']} of {t['reads']} file reads were of a file already read in that session: "
            "a shorter map or note of those files would save context."
        )
    if t["sessions"] and t["compactions"] / t["sessions"] >= 1:
        out.append(
            f"Context was compacted {t['compactions']} times over {t['sessions']} sessions: "
            "sessions are running long or loading too much."
        )
    if t["prompts"] and (t["interrupts"] + t["midturn_messages"]) / t["prompts"] > 0.2:
        out.append(
            f"You stepped in {t['interrupts'] + t['midturn_messages']} times over {t['prompts']} messages: "
            "either new ideas arriving or work drifting from what you meant."
        )
    if t["questions"] > t["sessions"]:
        out.append(f"{t['questions']} questions asked in {t['sessions']} sessions: aim for fewer.")
    for rule, n in t["refused"].most_common(2):
        out.append(f"Guard rule {rule} ({guard.RULES.get(rule, '?')}) stopped an agent {n} times.")
    return out


def report(root: Path, month: str) -> list[str]:
    sessions = list(load_month(root, month)["sessions"].values())
    if not sessions:
        return [f"Nothing recorded for {month}."]
    t = total(sessions)
    out = [
        f"Usage in {month}: {t['sessions']} sessions, {t['prompts']} messages from you, "
        f"{t['turns']} model turns, {t['minutes']} minutes working",
        f"  tokens: {t['output_tokens']:,} written, {t['input_tokens']:,} new input, "
        f"{t['cached_tokens']:,} from cache",
        f"  compactions {t['compactions']}, interrupts {t['interrupts']}, "
        f"messages while working {t['midturn_messages']}, questions {t['questions']}, "
        f"re-reads {t['rereads']} of {t['reads']}",
        "  by project:",
    ]
    for name in sorted({s["project"] for s in sessions}):
        p = total(s for s in sessions if s["project"] == name)
        out.append(f"    {name}: {p['sessions']} sessions, {p['output_tokens']:,} tokens written")
    out.append("  most used tools: " + ", ".join(f"{n} {c}" for n, c in t["tools"].most_common(6)))
    found = findings(t)
    out.append("Worth a look:" if found else "Nothing stands out.")
    out += [f"  - {line}" for line in found]
    return out


def waiting_review(root: Path, today: str) -> str:
    """The oldest finished month nobody has looked at, or nothing."""
    for month in months(root):
        if month < today[:7] and not load_month(root, month).get("reviewed"):
            return month
    return ""


def mark_reviewed(root: Path, month: str) -> bool:
    if month not in months(root):
        return False
    _write(month_path(root, month), load_month(root, month) | {"reviewed": True})
    return True


# -- the command ------------------------------------------------------------------------------------------------------


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    top = commands.add_parser(
        "usage",
        help="how work with agents goes: tokens, failures, compactions and more, counted by code",
        description="Counts Claude Code's own transcripts for this folder into the workspace's usage/, by month. "
        "Numbers and names only, never message text.",
    )
    sub = top.add_subparsers(dest="usage_command", required=True)
    sub.add_parser("collect", parents=parents, help="count new sessions (run by a session hook)")
    show = sub.add_parser("report", parents=parents, help="one month, and what stands out")
    show.add_argument("month", nargs="?", help="YYYY-MM (default: the latest)")
    done = sub.add_parser("reviewed", parents=parents, help="mark a month as looked at")
    done.add_argument("month")


def run(args: argparse.Namespace, workspace: Callable[[], Workspace], today: str) -> int:
    ws = workspace()
    if args.usage_command == "reviewed":
        ok = mark_reviewed(ws.root, args.month)
        print(f"{args.month}: marked as reviewed." if ok else f"Nothing recorded for {args.month}.")
        return 0 if ok else 1
    if args.usage_command == "report":
        with contextlib.suppress(OSError):
            collect(ws)
        month = args.month or (months(ws.root) or [today[:7]])[-1]
        print("\n".join(report(ws.root, month)))
        return 0
    # from a hook: quiet, and never in the way. The one line it may print reaches the session.
    with contextlib.suppress(Exception):
        collect(ws)
        if month := waiting_review(ws.root, today):
            print(
                f"Monthly usage review is due for {month}: run `keel usage report {month}`, propose changes to "
                f"the rules, the crew or Keel from what it shows, then `keel usage reviewed {month}`."
            )
    return 0
