"""What the crew's agents may run beyond the usual: said yes to by the owner, for one project, on this machine.

The planner lists the commands a job needs, so one yes to the plan covers them; a command that was refused is asked
about once. Kept in the owner's Keel folder, which a cloned repository cannot carry. The guard still stops pushes, new
branches and changes to its own settings, also when everything is allowed."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from keel.projectkey import user_dir

FILE = "crew-may.json"
EVERY = "*"  # in place of a project: all of them; in place of a command: any
MOST = 12
# their second word names the job, and what follows it only narrows it: `cargo test`, `make build`
TOOLS = {"cargo", "dotnet", "flutter", "go", "make", "mvn", "npm", "pnpm", "swift", "yarn"}
WHOLE = {"./gradlew", "gradle", "xcodebuild", "pytest"}  # every use builds or tests the project
HARMLESS = {"cat", "cd", "echo", "grep", "head", "ls", "pwd", "sort", "tail", "true", "wc"}
# what the guard refuses whatever the owner allowed here, so asking for it would lead nowhere
GUARDED = re.compile(
    r"\bgit\b[^;&|]*\s(?:push|branch|checkout|switch|worktree|--no-verify)\b|\bkeel guard\b"
)
_HEAD = re.compile(r"^#{1,4}\s*Commands\b.*$", re.IGNORECASE | re.MULTILINE)
_CODE = re.compile(r"^\s*(?:[-*]|\d+\.)\s+`([^`\n]+)`", re.MULTILINE)


def rules(command: str) -> list[str]:
    """What to allow so that this command runs, one for each program in it. A part that cannot be named exactly is
    left out: only "allow everything" covers it."""
    try:
        words = shlex.shlex(command, posix=False, punctuation_chars=True)
        words.whitespace_split = True
        tokens = list(words)
    except ValueError:
        return []
    parts: list[list[str]] = [[]]
    skipping = False  # after a redirect, up to the next program
    for token in tokens:
        if token in {"&&", "||", ";", "|", "&"}:
            parts.append([])
            skipping = False
        elif set(token) <= set("<>&|;()"):
            skipping = True
            if parts[-1] and parts[-1][-1].isdigit():
                parts[-1].pop()  # the 2 of `2>&1`
        elif not skipping:
            parts[-1].append(token)
    found = [rule for part in parts if part and (rule := _rule(part))]
    return list(dict.fromkeys(found))


def _rule(words: Sequence[str]) -> str:
    said = " ".join(words)
    if words[0] in HARMLESS or GUARDED.search(said) or re.search(r"[\"'$`,()*?\\]", said):
        return ""
    if words[0] in WHOLE:
        return f"{words[0]}:*"
    if words[0] in TOOLS and len(words) > 1 and not words[1].startswith("-"):
        return f"{words[0]} {words[1]}:*"
    return said


def plain(rule: str) -> str:
    """How a rule is shown: `cargo test …`."""
    return f"{rule[:-2]} …" if rule.endswith(":*") else rule


def named(document: str) -> list[str]:
    """The commands listed under a plan's `Commands` heading."""
    head = _HEAD.search(document)
    if not head:
        return []
    rest = document[head.end() :]
    following = re.search(r"^#{1,4}\s", rest, re.MULTILINE)
    return _CODE.findall(rest[: following.start()] if following else rest)[:MOST]


def missing(commands: Iterable[str], tools: Sequence[str]) -> list[str]:
    """The rules these commands need that the agent's tools do not give already."""
    if "Bash" in tools:
        return []
    have = [t[5:-1] for t in tools if t.startswith("Bash(")]

    def covered(rule: str) -> bool:
        said = rule.removesuffix(":*")
        return any(
            said == h or (h.endswith(":*") and (said + " ").startswith(h[:-2] + " ")) for h in have
        )

    wanted = dict.fromkeys(rule for c in commands for rule in rules(c))
    return [rule for rule in wanted if not covered(rule)][:MOST]


# -- what the owner allowed -------------------------------------------------------------------------------------------


def _all() -> dict[str, Any]:
    try:
        found = json.loads((user_dir() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _key(root: Path, project: str) -> str:
    return f"{root.resolve()}\n{project}"


def given(root: Path, project: str) -> list[str]:
    """The rules allowed for this project itself. `*` is every command."""
    found = _all().get(_key(root, project))
    return [r for r in found if isinstance(r, str)] if isinstance(found, list) else []


def tools(root: Path, project: str) -> list[str]:
    """For Claude Code's `--allowedTools`."""
    may = [*given(root, project), *given(root, EVERY)]
    return ["Bash"] if EVERY in may else [f"Bash({rule})" for rule in may]


def give(root: Path, project: str, wanted: Iterable[str]) -> None:
    _write(root, project, [*given(root, project), *wanted])


def take(root: Path, project: str, rule: str) -> None:
    _write(root, project, [r for r in given(root, project) if r != rule])


def _write(root: Path, project: str, may: list[str]) -> None:
    document = _all()
    document[_key(root, project)] = list(dict.fromkeys(may))
    path = user_dir() / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.tmp")
    draft.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    draft.replace(path)
