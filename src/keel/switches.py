"""On and off switches for actions and for the project's Claude Code skills.

A switch is apart from approval: saving an action again approves the new files but never switches it on. Who switched
it off is kept (per machine, in `local/switches.json`): what a person switched off only a person switches back on. A
skill is switched with Claude Code's own `skillOverrides` setting in the project's `.claude/settings.local.json`, so
the skill's files are never touched. This is a switch for Keel's tools, not a sandbox: a program that can edit files
can edit these too."""

from __future__ import annotations

import datetime
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel.errors import ConflictError, NotFoundError

SWITCHES = "switches.json"
SKILL_STATES = ("on", "name-only", "user-invocable-only", "off")


def project_of(root: Path) -> Path:
    """The folder the workspace serves: the one that holds `.keel`."""
    return root.parent if root.name == ".keel" else root


def _read(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _write(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def _entries(root: Path, kind: str) -> dict[str, Any]:
    found = _read(root / "local" / SWITCHES).get(kind, {})
    return found if isinstance(found, dict) else {}


def _keep(root: Path, kind: str, name: str, entry: dict[str, Any] | None) -> None:
    path = root / "local" / SWITCHES
    document = _read(path)
    entries = _entries(root, kind)
    if entry is None:
        if entries.pop(name, None) is None:
            return
    else:
        entries[name] = entry
    document[kind] = entries
    _write(path, document)


def _entry(person: bool, by: str, **extra: Any) -> dict[str, Any]:
    at = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    return {"person": person, "by": by, "at": at, **extra}


def _refusal(kind: str, name: str, how: str) -> ConflictError:
    return ConflictError(
        f"{kind} {name} was switched off by the user: only they can switch it on ({how}). Ask them."
    )


# -- actions ---------------------------------------------------------------------------------------------------------


def action_switches(root: Path) -> dict[str, Any]:
    """The actions that are off, by id."""
    return _entries(root, "actions")


def set_action(root: Path, action_id: str, on: bool, *, person: bool, by: str) -> None:
    entry = action_switches(root).get(action_id)
    if not on:
        if entry is None or person:
            _keep(root, "actions", action_id, _entry(person, by))
        return
    if entry is None:
        return
    if entry.get("person") and not person:
        how = f"the Controls page, or `keel actions on {action_id}` in their terminal"
        raise _refusal("action", action_id, how)
    _keep(root, "actions", action_id, None)


def forget_action(root: Path, action_id: str) -> None:
    _keep(root, "actions", action_id, None)


# -- skills ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Skill:
    name: str  # the folder name, which is what Claude Code switches by
    description: str
    state: str  # one of SKILL_STATES
    off_by_person: bool = False

    @property
    def on(self) -> bool:
        return self.state != "off"


def _local_settings(root: Path) -> Path:
    return project_of(root) / ".claude" / "settings.local.json"


def _overrides(path: Path) -> dict[str, Any]:
    found = _read(path).get("skillOverrides", {})
    return found if isinstance(found, dict) else {}


def _effective(root: Path) -> dict[str, Any]:
    """Claude Code's order: the user's own settings, then the project's, then the project's local ones."""
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    local = _local_settings(root)
    merged: dict[str, Any] = {}
    for path in (home / "settings.json", local.with_name("settings.json"), local):
        merged.update(_overrides(path))
    return merged


def _description(path: Path) -> str:
    """The `description` of a skill's frontmatter. Skills use real YAML, so only this one line (or block) is read."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return ""
    head = re.match(r"---\s*\n(.*?)\n---", text, re.DOTALL)
    if head is None:
        return ""
    found = re.search(r"^description:[ \t]*(.*)((?:\n[ \t]+.*)*)", head[1], re.MULTILINE)
    if found is None:
        return ""
    first = found[1].strip()
    value = found[2] if first in (">", "|", ">-", "|-", "") else first + found[2]
    return " ".join(value.split()).strip("\"'")[:200]


def skills(root: Path) -> list[Skill]:
    """The project's skills (`.claude/skills/<name>/SKILL.md`) and where each stands."""
    folder = project_of(root) / ".claude" / "skills"
    if not folder.is_dir():
        return []
    effective = _effective(root)
    entries = _entries(root, "skills")
    found: list[Skill] = []
    for entry in sorted(folder.iterdir()):
        manifest = entry / "SKILL.md"
        if entry.name.startswith(".") or not manifest.is_file():
            continue
        state = effective.get(entry.name, "on")
        state = state if state in SKILL_STATES else "on"
        known = entries.get(entry.name)
        by_person = state == "off" and (not isinstance(known, dict) or bool(known.get("person")))
        found.append(Skill(entry.name, _description(manifest), state, by_person))
    return found


def _writable_settings(path: Path) -> dict[str, Any]:
    """The local settings as they are, refusing to go on when writing would lose what is there."""
    if not path.exists():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        document = None
    if not isinstance(document, dict) or not isinstance(document.get("skillOverrides", {}), dict):
        raise ConflictError(
            ".claude/settings.local.json cannot be read as settings: fix it first, nothing was written"
        )
    return document


def set_skill(root: Path, name: str, on: bool, *, person: bool, by: str) -> None:
    current = next((s for s in skills(root) if s.name == name), None)
    if current is None:
        raise NotFoundError(f"there is no skill {name!r} in .claude/skills/")
    path = _local_settings(root)
    document = _writable_settings(path)
    overrides = dict(document.get("skillOverrides", {}))
    known = _entries(root, "skills").get(name)

    def save() -> None:
        if overrides:
            document["skillOverrides"] = overrides
        else:
            document.pop("skillOverrides", None)
        _write(path.resolve(), document)  # a linked settings file stays a link

    if not on:
        if current.on:
            previous = overrides.get(name)
            overrides[name] = "off"
            save()
            _keep(root, "skills", name, _entry(person, by, previous=previous))
        elif person:  # already off: now it is the person's, whoever did it first
            previous = known.get("previous") if isinstance(known, dict) else None
            _keep(root, "skills", name, _entry(person, by, previous=previous))
        return
    if current.on:
        _keep(root, "skills", name, None)
        return
    if current.off_by_person and not person:
        raise _refusal("skill", name, f"the Controls page, or `keel skills on {name}`")
    previous = known.get("previous") if isinstance(known, dict) else None
    if previous in SKILL_STATES and previous != "off":
        overrides[name] = previous
    else:
        overrides.pop(name, None)
    save()
    if _effective(root).get(name) == "off":  # switched off further up: say "on" here
        overrides[name] = "on"
        save()
    _keep(root, "skills", name, None)
