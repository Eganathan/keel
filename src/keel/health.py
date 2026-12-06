"""The doctor's second half: probes, a drift check, and safe repairs with a way back.

`keel.doctor.diagnose` reads files and never writes. This module adds what the design promised for M3:

- **Probes** call every read-only tool against the workspace the way an agent would and report any that fail
  (an error) or take longer than a limit (a warning). Read tools only; nothing is written.
- **Drift** compares the installed core's files with the hashes recorded when it was installed, so an edited
  core is reported ("modified core"). Reporting is all it does; customising belongs in data or an action.
- **Repairs** fix only what is safe and mechanical: leftover temporary files from an interrupted write are
  moved aside (never deleted) and the `local/` folder is added to `.gitignore`. Every repair is recorded in a
  backup folder, and `undo_repairs` puts everything back. Items, collections and workflows are never touched.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import importlib.metadata
import json
import shutil
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from keel.doctor import Finding
from keel.errors import ConflictError, KeelError, ValidationError
from keel.store import _TMP_PREFIX, Workspace, _write_json
from keel.tools import Toolbox

PROBE_LIMIT = 2.0  # seconds one tool call may take before it is reported as slow
DISTRIBUTION = "keelhq"
CORE_PREFIX = "keel/"
BACKUPS = Path("local") / "repair-backup"
MANIFEST = "manifest.json"
IGNORE_LINE = "local/"


# -- probes ---------------------------------------------------------------------------------------------


def _probe_calls(workspace: Workspace) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = [
        ("get_context", {}),
        ("list_collections", {}),
        ("list_workflows", {}),
        ("list_connectors", {}),
        ("briefing", {}),
        ("discover", {}),
        ("search", {"query": "keel"}),
    ]
    calls += [
        ("list_items", {"collection": c.id, "limit": 1})
        for c in workspace.list_collections(skip_invalid=True)
    ]
    return calls


def probe(root: str | Path, limit: float = PROBE_LIMIT) -> list[Finding]:
    """Call each read tool once. Never writes, and never raises for a problem in the workspace."""
    try:
        workspace = Workspace.open(root)
        toolbox = Toolbox(workspace, read_only=True, client="probe")
        calls = _probe_calls(workspace)
    except KeelError as error:
        return [Finding("error", "probe", "", f"the workspace could not be opened: {error}")]
    findings: list[Finding] = []
    for name, arguments in calls:
        label = name if "collection" not in arguments else f"{name} {arguments['collection']}"
        started = time.perf_counter()
        try:
            toolbox.call(name, arguments)
        except KeelError as error:
            findings.append(Finding("error", "probe", "", f"{label} failed: {error}"))
            continue
        elapsed = time.perf_counter() - started
        if elapsed > limit:
            findings.append(
                Finding("warning", "slow", "", f"{label} took {elapsed:.1f}s (limit {limit:.1f}s)")
            )
    return findings


# -- drift ----------------------------------------------------------------------------------------------


class _RecordedFile(Protocol):
    hash: Any

    def locate(self) -> Any: ...

    def __str__(self) -> str: ...


def _digest(path: Path) -> str:
    raw = hashlib.sha256(path.read_bytes()).digest()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def check_drift(files: Iterable[_RecordedFile]) -> list[Finding]:
    """One warning naming every core file that differs from, or has vanished since, installation."""
    changed: list[str] = []
    for recorded in files:
        name = str(recorded).replace("\\", "/")
        if not name.startswith(CORE_PREFIX) or name.endswith(".pyc") or recorded.hash is None:
            continue
        if recorded.hash.mode != "sha256":
            continue
        path = Path(recorded.locate())
        try:
            same = path.is_file() and _digest(path) == recorded.hash.value
        except OSError:
            same = False
        if not same:
            changed.append(name)
    if not changed:
        return []
    shown = ", ".join(sorted(changed)[:10]) + (" and more" if len(changed) > 10 else "")
    return [
        Finding(
            "warning",
            "drift",
            "",
            f"modified core: {len(changed)} installed file(s) differ from the release ({shown}). "
            "Put changes in the workspace or an overrides/ folder, or reinstall to get the release back",
        )
    ]


def installed_drift() -> list[Finding]:
    """`check_drift` for the installed package. A source checkout (editable install) has nothing to compare."""
    try:
        distribution = importlib.metadata.distribution(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return []
    direct = distribution.read_text("direct_url.json")
    if direct:
        try:
            if json.loads(direct).get("dir_info", {}).get("editable"):
                return []
        except json.JSONDecodeError:
            pass
    return check_drift(distribution.files or [])


# -- repairs --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Repair:
    kind: str  # "temp-file" or "gitignore"
    where: str  # a path relative to the workspace folder
    description: str


def _temp_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for folder in [
        root / "workflows",
        *sorted((root / "collections").glob("*")),
        *sorted((root / "collections").glob("*/items")),
    ]:
        if folder.is_dir():
            found += [
                p
                for p in sorted(folder.iterdir())
                if p.is_file() and p.name.startswith(_TMP_PREFIX)
            ]
    return found


def _ignored(root: Path) -> bool:
    gitignore = root / ".gitignore"
    return gitignore.is_file() and IGNORE_LINE in gitignore.read_text(encoding="utf-8").splitlines()


def plan_repairs(root: str | Path) -> list[Repair]:
    """What `apply_repairs` would do. Reads only."""
    base = Path(root)
    plan = [
        Repair(
            "temp-file",
            path.relative_to(base).as_posix(),
            "leftover temporary file from an interrupted write: move it aside",
        )
        for path in _temp_files(base)
    ]
    if (base / "local").is_dir() and not _ignored(base):
        plan.append(Repair("gitignore", ".gitignore", "add local/ to .gitignore"))
    return plan


def _add_ignore(root: Path) -> None:
    gitignore = root / ".gitignore"
    current = gitignore.read_text(encoding="utf-8") if gitignore.is_file() else ""
    lead = "\n" if current and not current.endswith("\n") else ""
    gitignore.write_text(current + lead + IGNORE_LINE + "\n", encoding="utf-8")


def apply_repairs(root: str | Path, repairs: list[Repair]) -> Path | None:
    """Carry out `repairs`, recording each in a new backup folder (returned). Nothing to do: returns None."""
    if not repairs:
        return None
    base = Path(root)
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = base / BACKUPS / stamp
    (backup / "files").mkdir(parents=True)
    gitignore = base / ".gitignore"
    manifest: dict[str, Any] = {
        "moves": [],
        "gitignore_before": gitignore.read_text(encoding="utf-8") if gitignore.is_file() else None,
    }
    for repair in repairs:
        if repair.kind != "temp-file":
            continue
        source = base / repair.where
        if source.is_file():
            target = backup / "files" / repair.where
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(source, target)
            manifest["moves"].append(repair.where)
    if not _ignored(base):  # the backup folder itself lives in local/
        _add_ignore(base)
    _write_json(backup / MANIFEST, manifest)
    return backup


def undo_repairs(root: str | Path, backup: str | Path) -> None:
    """Put back everything one `apply_repairs` moved or changed, then remove its backup folder."""
    base = Path(root).resolve()
    folder = Path(backup)
    manifest_path = folder / MANIFEST
    if not manifest_path.is_file() or not folder.resolve().is_relative_to(base):
        raise ValidationError("not a repair backup folder of this workspace", [])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    moves: list[str] = manifest["moves"]
    for where in moves:
        destination = (base / where).resolve()
        if not destination.is_relative_to(base):
            raise ValidationError("the backup names a path outside the workspace", [])
        if destination.exists():
            raise ConflictError(f"{where} exists again: nothing was undone")
    for where in moves:
        destination = base / where
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(folder / "files" / where, destination)
    gitignore = base / ".gitignore"
    before = manifest["gitignore_before"]
    if before is None:
        gitignore.unlink(missing_ok=True)
    else:
        gitignore.write_text(before, encoding="utf-8")
    shutil.rmtree(folder)


def latest_backup(root: str | Path) -> Path | None:
    folder = Path(root) / BACKUPS
    found = (
        sorted(p for p in folder.iterdir() if (p / MANIFEST).is_file()) if folder.is_dir() else []
    )
    return found[-1] if found else None
