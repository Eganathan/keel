"""`/commands` sent from the phone.

A few are answered by Keel itself, at once, without waking Claude (`/help`, `/status`, `/todos`, `/keep`). Any other
`/name` is looked up in the project the message is addressed to, as one of its approved Keel actions or its own Claude
Code command (`.claude/commands/name.md`, then the user's), and handed to Claude as the instruction to carry out. An
unknown one is answered and never passed on. Text after the command is data for the command, not an instruction to
Claude beyond it."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from keel import frontmatter

MAX_BODY = 3000
LOCAL = {
    "help": "what you can send from here",
    "status": "this machine and the waiting sessions",
    "todos": "the next five open todos of the project",
    "keep": "listen for another full window (and hold the Mac awake again)",
    "projects": "the project names Keel knows (use @name to address one)",
    "stop": "halt the project that is working, at its next step",
}
PRIORITY = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "high": 1, "medium": 2, "low": 3}
_COMMAND = re.compile(r"^/([A-Za-z][A-Za-z0-9_-]{0,40})(?:@\w+)?(?:\s+(.*))?$", re.S)


def parse(text: str) -> tuple[str, str] | None:
    found = _COMMAND.match(text.strip())
    return (found.group(1).lower(), (found.group(2) or "").strip()) if found else None


def workspace_of(cwd: str | None) -> Path | None:
    if not cwd:
        return None
    start = Path(cwd).resolve()
    for folder in (start, *start.parents):
        if (folder / ".keel" / "keel.config.json").is_file():
            return folder / ".keel"
    return None


def _command_file(cwd: str | None, name: str) -> Path | None:
    candidates = ([Path(cwd) / ".claude" / "commands" / f"{name}.md"] if cwd else []) + [
        Path.home() / ".claude" / "commands" / f"{name}.md"
    ]
    return next((p for p in candidates if p.is_file()), None)


def _command_body(path: Path) -> tuple[str, str]:
    """(description, body) of a Claude Code command file, whatever its frontmatter looks like."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        values, body = frontmatter.split(text, "command file")
        return frontmatter.as_text(values, "description"), body
    except Exception:  # noqa: BLE001 - a command file the strict reader refuses is still a command
        return "", re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)


def _runnable_actions(cwd: str | None) -> dict[str, Any]:
    from keel import actions

    root = workspace_of(cwd)
    if root is None:
        return {}
    return {
        r.id: r.action
        for r in actions.listing(root)
        if r.status == "approved" and r.action is not None and not r.action.on
    }


def known(cwd: str | None) -> dict[str, str]:
    """Every command that works for this project, with what it is for."""
    found: dict[str, str] = {name: text for name, text in LOCAL.items()}
    for name, action in _runnable_actions(cwd).items():
        found.setdefault(name, action.description)
    folders = ([Path(cwd) / ".claude" / "commands"] if cwd else []) + [
        Path.home() / ".claude" / "commands"
    ]
    for folder in folders:
        for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
            found.setdefault(path.stem.lower(), _command_body(path)[0] or "a project command")
    return found


def instruction(cwd: str | None, name: str, args: str) -> str | None:
    """What to tell Claude for `/name args`, or None when this project has no such command."""
    actions_here = _runnable_actions(cwd)
    said = (
        f"The user sent the command /{name}" + (f" {args}" if args else "") + " from their phone."
    )
    if name in actions_here:
        action = actions_here[name]
        how = (
            f"Run the Keel action `{name}` with the run_action tool"
            if action.script is not None
            else f"Carry out the Keel action `{name}`"
        )
        return f"{said} {how}, then follow its instructions:\n\n{action.body[:MAX_BODY]}"
    path = _command_file(cwd, name)
    if path is not None:
        _, body = _command_body(path)
        return f"{said} Carry out this command:\n\n{body.replace('$ARGUMENTS', args)[:MAX_BODY]}"
    return None


def help_text(cwd: str | None) -> str:
    lines = ["You can send:"]
    lines += [f"/{n}: {d}" for n, d in sorted(known(cwd).items())]
    lines.append("Reply to a message, or start with @project, to choose the project.")
    return "\n".join(lines)


def todos_text(cwd: str | None) -> str:
    root = workspace_of(cwd)
    if root is None:
        return "No Keel workspace in this project."
    from keel.errors import KeelError
    from keel.store import Workspace

    try:
        items = [i for i in Workspace.open(root).list_items("todos") if i.state == "open"]
    except KeelError:
        return "This project has no todos collection."
    items.sort(key=lambda i: (PRIORITY.get(str(i.fields.get("priority")), 9), i.id))
    if not items:
        return "No open todos."
    return "Next todos:\n" + "\n".join(
        f"{i.id} [{i.fields.get('priority', '-')}]: {i.title}" for i in items[:5]
    )


def battery() -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(  # noqa: S603, S607 - fixed arguments
            ["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"(\d+)%;\s*([a-z ]+);", out)
    return f"{found.group(1)}%, {found.group(2).strip()}" if found else None


def status_text(project: str, idle: float | None, waiting: list[str], paused: bool) -> str:
    if idle is None:
        keyboard = "keyboard: unknown (counted as away)"
    elif idle < 90:
        keyboard = f"keyboard: someone is at the Mac (idle {int(idle)} s)"
    else:
        keyboard = f"keyboard: away (idle {int(idle // 60)} min)"
    lines = [f"project: {project}", keyboard]
    power = battery()
    if power:
        lines.append(f"battery: {power}")
    lines.append("waiting for you: " + (", ".join(waiting) if waiting else "no session"))
    if paused:
        lines.append("Keel's extensions are paused")
    return "\n".join(lines)
