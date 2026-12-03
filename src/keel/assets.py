"""The agent files Keel generated into a project (the two skills and the AGENTS.md block): are they current?

Each carries a stamp (`keel.stamp`), so for every file there are five answers:

- `missing`: not installed. Not a fault.
- `current`: it is what this Keel would write now.
- `stale`: Keel's own text has changed since it was written; refreshing is safe.
- `edited`: a person changed it after Keel wrote it. Left alone unless forced.
- `unstamped`: written before stamps existed, so it cannot be told apart from an edit. Left alone unless forced.

The settings file and `.mcp.json` are not here: Keel only merges one entry into them, and that entry does not change.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from keel.agents import BEGIN, END, FilePlan, plan_agent_files, write_plans
from keel.errors import ConflictError
from keel.stamp import read_stamp

KINDS = ("skill", "agents-md")  # what plan_agent_files is asked for; the stamped ones


@dataclass(frozen=True)
class AssetStatus:
    label: str
    path: Path
    state: str  # missing, current, stale, edited, unstamped, unreadable
    version: str | None = None  # the Keel that wrote it, when stamped


@dataclass(frozen=True)
class AssetResult:
    status: AssetStatus
    action: str


def _inner(kind: str, text: str | None) -> str | None:
    """The stamped text of an installed file: the whole file for a skill, the part between the markers of a block."""
    if text is None:
        return None
    if kind != "block":
        return text
    start, end = text.find(BEGIN), text.find(END)
    if start == -1 or end == -1 or end < start:
        return None
    return text[start + len(BEGIN) : end].lstrip("\n")


def _status(plan: FilePlan) -> AssetStatus:
    installed = _inner(plan.kind, plan.current)
    if installed is None:
        return AssetStatus(plan.label, plan.path, "missing")
    mine = read_stamp(installed)
    if mine is None:
        return AssetStatus(plan.label, plan.path, "unstamped")
    wanted = read_stamp(_inner(plan.kind, plan.proposed) or "")
    if not mine.intact:
        state = "edited"
    elif wanted is not None and mine.sha != wanted.sha:
        state = "stale"
    else:
        state = "current"
    return AssetStatus(plan.label, plan.path, state, mine.version)


def _plans(project: Path) -> list[FilePlan]:
    plans: list[FilePlan] = []
    for kind in KINDS:
        try:
            plans += plan_agent_files(project, kind)
        except ConflictError:  # broken AGENTS.md markers: not ours to guess at
            continue
    return plans


def asset_statuses(project: Path) -> list[AssetStatus]:
    return [_status(plan) for plan in _plans(project)]


def update_assets(
    project: Path, *, force: bool = False, dry_run: bool = False
) -> list[AssetResult]:
    """Refresh the installed assets that are stale; with `force` also the edited and unstamped ones. Never
    installs what is missing (that is `init-agent`)."""
    results: list[AssetResult] = []
    for plan in _plans(project):
        status = _status(plan)
        refresh = status.state == "stale" or (force and status.state in {"edited", "unstamped"})
        if refresh:
            if not dry_run:
                write_plans([plan])
            action = "would update" if dry_run else "updated"
        elif status.state == "current":
            action = "up to date"
        elif status.state == "missing":
            action = "not installed (keel init-agent installs it)"
        else:
            why = (
                "edited by hand"
                if status.state == "edited"
                else "written by an older Keel, without a stamp"
            )
            action = f"kept ({why}; --force replaces it)"
        results.append(AssetResult(status, action))
    return results


def asset_problems(project: Path) -> list[str]:
    """What the doctor should say about installed assets, each ending with the fix. An asset a person edited, or
    one that is not installed, is a choice and gets no message."""
    problems: list[str] = []
    for s in asset_statuses(project):
        if s.state == "stale":
            problems.append(
                f"agent setup: the installed {s.label} is out of date with this Keel "
                f"(written by v{s.version}); refresh it with: keel update-agent"
            )
        elif s.state == "unstamped":
            problems.append(
                f"agent setup: the installed {s.label} was written by an older Keel and cannot be "
                "refreshed automatically; replace it with: keel update-agent --force"
            )
    return problems
