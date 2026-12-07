"""The permission rules Keel's features need, asked for once, in setup, as the exact rule a person says yes to.

Claude Code asks before it runs a tool or a command the first time. Several of Keel's own flows stop on that question
at the worst moment (a 'push' sent from the phone, the Keel tools on a first call). Setup lists the rules the person's
chosen features need, each as the exact text that would be written (never broader than one command or one server), and
writes them to the project's local settings file (not committed) only after a yes at a terminal. An agent can read the
list and propose; it has no way to write them."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel import notify
from keel.projects import project_dir
from keel.store import Workspace

DECLINED = "permissions-declined"


@dataclass(frozen=True)
class Suggestion:
    id: str
    rules: tuple[str, ...]
    why: str
    applies: Callable[[Workspace], bool] = lambda ws: True


def _telegram_on(_: Workspace) -> bool:
    return notify.load_config(notify.user_dir()) is not None


SUGGESTIONS: tuple[Suggestion, ...] = (
    Suggestion(
        "keel-tools",
        ("mcp__keel",),
        "let the agent use Keel's tools (todos, notes, the briefing, confirm) without asking on each first call",
    ),
    Suggestion(
        "keel-read",
        (
            "Bash(keel list *)",
            "Bash(keel show *)",
            "Bash(keel search *)",
            "Bash(keel briefing*)",
            "Bash(keel doctor*)",
            "Bash(keel docs*)",
            "Bash(keel log*)",
        ),
        "the keel command's read-only commands: the fallback when the Keel tools are not connected",
    ),
    Suggestion(
        "git-push-main",
        ("Bash(git push origin main)",),
        "push the main branch without asking: what a 'push' replied from your phone needs",
        _telegram_on,
    ),
)


def suggestions(workspace: Workspace) -> list[Suggestion]:
    """The suggestions that apply to this workspace's chosen features."""
    return [s for s in SUGGESTIONS if s.applies(workspace)]


def local_settings(workspace: Workspace) -> Path:
    return project_dir(workspace) / ".claude" / "settings.local.json"


def _allowed(path: Path) -> set[str]:
    try:
        document: Any = json.loads(path.read_text(encoding="utf-8"))
        allow = document["permissions"]["allow"]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return {r for r in allow if isinstance(r, str)} if isinstance(allow, list) else set()


def allowed_rules(workspace: Workspace) -> set[str]:
    """Every rule already allowed, in the project's settings, its local settings or the user's own."""
    folder = project_dir(workspace) / ".claude"
    return (
        _allowed(folder / "settings.json")
        | _allowed(folder / "settings.local.json")
        | _allowed(notify.claude_settings_path())
    )


def declined(workspace: Workspace) -> bool:
    return (workspace.root / "local" / DECLINED).is_file()


def missing(workspace: Workspace) -> list[Suggestion]:
    have = allowed_rules(workspace)
    return [s for s in suggestions(workspace) if not set(s.rules) <= have]


def decline(workspace: Workspace) -> None:
    """The person said no thanks: setup stops asking (the marker stays on this machine)."""
    marker = workspace.root / "local" / DECLINED
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("no thanks\n", encoding="utf-8")


def add(workspace: Workspace, ids: list[str]) -> list[str]:
    """Write the rules of these suggestions to the project's local settings, merged with what is there. Returns the
    rules that were new. A settings file that is not understood raises ValueError and is left exactly as it is."""
    wanted = [r for s in suggestions(workspace) if s.id in ids for r in s.rules]
    path = local_settings(workspace)
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        settings: Any = json.loads(existing) if existing.strip() else {}
    except json.JSONDecodeError as error:
        raise ValueError(f"{path.name} is not valid JSON; fix it by hand first") from error
    if not isinstance(settings, dict):
        raise ValueError(f"{path.name} is not a JSON object; fix it by hand first")
    block = settings.setdefault("permissions", {})
    allow = block.setdefault("allow", [])
    if not isinstance(block, dict) or not isinstance(allow, list):
        raise ValueError(
            f"{path.name} has a permissions entry that is not shaped as expected; fix it by hand first"
        )
    new = [r for r in wanted if r not in allow]
    if not new:
        return []
    if existing:
        path.with_name(path.name + ".keel-backup").write_text(existing, encoding="utf-8")
    allow.extend(new)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return new
