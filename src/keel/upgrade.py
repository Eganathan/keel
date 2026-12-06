"""Upgrading a workspace to a newer Keel, safely.

A workspace's *format* is the `schema_version` in its config. This Keel understands formats up to `FORMAT_VERSION`:

- A workspace in a **newer** format is refused (never written to), with the command that upgrades Keel.
- A workspace in an **older** format is brought forward by migrations, one per format step, in order. Each is a
  function that rewrites files in place. `upgrade` snapshots the workspace first, runs them, records the new
  format, and puts the snapshot back if any migration fails, so a failed upgrade changes nothing.
- The snapshot of the last upgrades is kept in `local/upgrade-backup/` (git-ignored) so `undo_upgrade` can restore
  it.

To change the data format in a later release: bump `keel.model.SCHEMA_VERSION`, change the schemas, add one
`Migration(old, new, "what changes", function)` to `MIGRATIONS`, and add a fixture workspace of the previous
release under `tests/fixtures/workspaces/` (see `tests/contracts/test_upgrade_fixtures.py`). Nothing else changes.

This module reads and writes files only; it does not import the store, so the store can use `check_format`.
"""

from __future__ import annotations

import datetime
import json
import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel.errors import ConflictError, NotFoundError
from keel.model import SCHEMA_VERSION

FORMAT_VERSION = SCHEMA_VERSION
CONFIG = "keel.config.json"
BACKUPS = Path("local") / "upgrade-backup"
KEEP_BACKUPS = 5
SKIP = {"local"}  # per-machine state, never part of a snapshot


@dataclass(frozen=True)
class Migration:
    from_version: int
    to_version: int
    description: str
    run: Callable[[Path], None]  # rewrites the workspace at this root in place


def _format_one(root: Path) -> None:
    """Format 0 (the alphas) to format 1 (frozen, see docs/stability.md): the only change is the version number in
    each document. It is edited in place in the text, so every other byte of every file stays exactly as it was."""
    for path in sorted(root.rglob("*.json")):
        if "local" in path.relative_to(root).parts:
            continue
        text = path.read_text(encoding="utf-8")
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            continue  # not ours to touch; the doctor reports it
        if not isinstance(document, dict) or document.get("schema_version") != 0:
            continue
        moved = re.sub(r'("schema_version"\s*:\s*)0\b', r"\g<1>1", text, count=1)
        if json.loads(moved) != {
            **document,
            "schema_version": 1,
        }:  # the first match was not the top-level key
            moved = (
                json.dumps({**document, "schema_version": 1}, indent=2, ensure_ascii=False) + "\n"
            )
        path.write_text(moved, encoding="utf-8")


# One entry per format change, in order.
MIGRATIONS: list[Migration] = [
    Migration(
        0,
        1,
        "the data format is frozen at 1 (only the version number in each file changes)",
        _format_one,
    )
]


@dataclass
class UpgradeResult:
    applied: list[Migration] = field(default_factory=list)
    backup: Path | None = None
    dry_run: bool = False
    from_version: int = 0
    to_version: int = 0

    @property
    def nothing_to_do(self) -> bool:
        return not self.applied


def _read_config(root: Path) -> dict[str, Any]:
    path = root / CONFIG
    if not path.is_file():
        raise NotFoundError(f"{root} is not a Keel workspace (no {CONFIG})")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ConflictError(f"{CONFIG} is not a JSON object")
    return document


def workspace_format(root: Path) -> int:
    version = _read_config(root).get("schema_version", 0)
    return version if isinstance(version, int) else 0


def check_format(version: int, target: int | None = None) -> None:
    """Refuse a workspace this Keel must not touch. Called before the config is validated, so the message is the
    useful one and not a schema error."""
    target = FORMAT_VERSION if target is None else target
    if version > target:
        raise ConflictError(
            f"this workspace uses data format {version}, newer than this Keel understands ({target}); "
            'upgrade Keel with: uv tool upgrade --prerelease allow "keelhq[mcp]"'
        )
    if version < target:
        raise ConflictError(
            f"this workspace uses an older data format ({version}); bring it forward with: keel upgrade"
        )


def pending(
    root: Path, migrations: Sequence[Migration] | None = None, target: int | None = None
) -> list[Migration]:
    """The migrations that would bring the workspace at `root` to `target` (default: this Keel's format)."""
    chosen = MIGRATIONS if migrations is None else migrations
    goal = FORMAT_VERSION if target is None else target
    version = workspace_format(root)
    if version > goal:
        check_format(version, goal)
    steps: list[Migration] = []
    while version < goal:
        step = next((m for m in chosen if m.from_version == version), None)
        if step is None:
            raise ConflictError(
                f"no migration from data format {version}: this Keel cannot bring the workspace forward"
            )
        steps.append(step)
        version = step.to_version
    return steps


def _copy_tree(source: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for entry in source.iterdir():
        if entry.name in SKIP:
            continue
        target = dest / entry.name
        if entry.is_dir():
            _copy_tree(entry, target)
        else:
            shutil.copy2(entry, target)


def _clear(root: Path) -> None:
    for entry in root.iterdir():
        if entry.name in SKIP:
            continue
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()


def _restore(backup: Path, root: Path) -> None:
    _clear(root)
    _copy_tree(backup, root)


def _write_version(root: Path, version: int) -> None:
    document = _read_config(root)
    document["schema_version"] = version
    (root / CONFIG).write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _prune(root: Path) -> None:
    folders = sorted(p for p in (root / BACKUPS).glob("*") if p.is_dir())
    for old in folders[:-KEEP_BACKUPS]:
        shutil.rmtree(old)


def upgrade(
    root: str | Path,
    migrations: Sequence[Migration] | None = None,
    *,
    target: int | None = None,
    dry_run: bool = False,
) -> UpgradeResult:
    """Bring the workspace forward. All or nothing: a failure restores the snapshot taken before the first step."""
    path = Path(root)
    steps = pending(path, migrations, target)
    result = UpgradeResult(
        applied=steps,
        dry_run=dry_run,
        from_version=workspace_format(path),
        to_version=steps[-1].to_version if steps else workspace_format(path),
    )
    if not steps or dry_run:
        return result
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path / BACKUPS / stamp
    _copy_tree(path, backup)
    try:
        for step in steps:
            step.run(path)
            _write_version(path, step.to_version)
    except Exception as error:
        _restore(backup, path)
        shutil.rmtree(backup, ignore_errors=True)
        raise ConflictError(
            f"upgrade step '{step.description}' failed ({type(error).__name__}); the workspace was restored "
            "and nothing was changed"
        ) from error
    result.backup = backup
    _prune(path)
    return result


def latest_upgrade_backup(root: str | Path) -> Path | None:
    folders = sorted(p for p in (Path(root) / BACKUPS).glob("*") if p.is_dir())
    return folders[-1] if folders else None


def undo_upgrade(root: str | Path) -> Path:
    """Put the workspace back as it was before the last upgrade. Returns the snapshot that was restored."""
    path = Path(root)
    backup = latest_upgrade_backup(path)
    if backup is None:
        raise ConflictError("there is no upgrade to undo")
    _restore(backup, path)
    shutil.rmtree(backup)
    return backup
