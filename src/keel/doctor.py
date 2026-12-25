"""The doctor: read a workspace's files as they are and report what is wrong, without changing anything.

Unlike `Workspace`, which stops at the first bad file, the doctor reads every file on its own and collects
findings, so one broken item does not hide the rest. Messages name files, fields and variables, never values.

Severity: an `error` is something the store would refuse or that breaks a relation; a `warning` is something
worth a look that does not break anything (an unset secret variable, a missing linked file, a leftover temp file).
"""

from __future__ import annotations

import datetime
import json
import shutil
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel import actions, hooks, logbook, pai, private
from keel.assets import asset_problems
from keel.carried import WHY, carried
from keel.errors import ConflictError, KeelError, ValidationError
from keel.gitlinks import link_problems
from keel.leaks import problems as leak_problems
from keel.model import Collection, Item
from keel.projects import project_problems
from keel.secrets import SecretRef, keychain_has
from keel.spec import validate
from keel.store import _TMP_PREFIX, Workspace, _is_date, _is_url, check_fields
from keel.upgrade import check_format
from keel.wiring import wiring_problems
from keel.workflow import ANY, Workflow


@dataclass(frozen=True)
class Finding:
    severity: str  # "error" or "warning"
    code: str  # missing, invalid-json, schema, mismatch, inconsistent, unreachable, secret, path, stray, wiring, format, git
    where: str  # a path inside the workspace, or "" for the workspace as a whole
    message: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    counts: dict[str, int] = field(
        default_factory=lambda: {"workflows": 0, "collections": 0, "items": 0}
    )

    @property
    def errors(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning")

    @property
    def ok(self) -> bool:
        return self.errors == 0

    def to_document(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": self.errors,
            "warnings": self.warnings,
            "counts": dict(self.counts),
            "findings": [f.__dict__ for f in self.findings],
        }


class _Run:
    def __init__(self, root: Path, environ: Mapping[str, str]) -> None:
        self.root = root
        self.environ = environ
        self.report = Report()

    def add(self, severity: str, code: str, path: Path | None, message: str) -> None:
        where = "" if path is None else path.relative_to(self.root).as_posix()
        self.report.findings.append(Finding(severity, code, where, message))

    def error(self, code: str, path: Path | None, message: str) -> None:
        self.add("error", code, path, message)

    def warn(self, code: str, path: Path | None, message: str) -> None:
        self.add("warning", code, path, message)

    def load(self, path: Path, kind: str) -> Any | None:
        """The document in `path` if it is valid JSON and satisfies the `kind` schema; else a finding and None."""
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except OSError:
            self.error("missing", path, "the file cannot be read")
            return None
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            line = getattr(error, "lineno", None)
            self.error("invalid-json", path, f"not valid JSON{f' (line {line})' if line else ''}")
            return None
        try:
            validate(kind, document)
        except ValidationError as error:
            for problem in error.problems or [str(error)]:
                self.error("schema", path, problem)
            return None
        return document

    def stray(self, directory: Path, allowed_suffix: str = ".json") -> list[Path]:
        """The files of a folder worth reading; leftover temporary files and unknown files become warnings."""
        files: list[Path] = []
        for entry in sorted(directory.iterdir()):
            if entry.is_dir():
                continue
            if entry.name.startswith(_TMP_PREFIX):
                self.warn("stray", entry, "leftover temporary file from an interrupted write")
            elif entry.suffix == allowed_suffix:
                files.append(entry)
            else:
                self.warn("stray", entry, "not a Keel file")
        return files


def _reachable(workflow: Workflow) -> set[str]:
    seen = {workflow.initial.id}
    queue = deque(seen)
    while queue:
        current = queue.popleft()
        for move in workflow.moves:
            if move.from_state in (current, ANY) and move.to not in seen:
                seen.add(move.to)
                queue.append(move.to)
    return seen


def _check_workflows(run: _Run) -> dict[str, Workflow]:
    folder = run.root / "workflows"
    workflows: dict[str, Workflow] = {}
    if not folder.is_dir():
        return workflows
    for path in run.stray(folder):
        run.report.counts["workflows"] += 1
        document = run.load(path, "workflow")
        if document is None:
            continue
        if document["id"] != path.stem:
            run.error("mismatch", path, "the workflow id does not match the file name")
        workflow = Workflow.from_document(document)
        try:
            workflow.check()
        except ValidationError as error:
            for problem in error.problems:
                run.error("inconsistent", path, problem)
            continue
        workflows[workflow.id] = workflow
        for state_id in sorted({s.id for s in workflow.states} - _reachable(workflow)):
            run.warn(
                "unreachable", path, f"state {state_id} cannot be reached from the initial state"
            )
    return workflows


def _check_workflow_rules(
    run: _Run, workflows: Mapping[str, Workflow], collections: Mapping[str, Collection]
) -> None:
    for workflow in workflows.values():
        path = run.root / "workflows" / f"{workflow.id}.json"
        if any(r.type == "require_verified" for m in workflow.moves for r in m.rules):
            for collection in collections.values():
                names = {f.name for f in collection.fields}
                if (
                    collection.workflow == workflow.id
                    and not {"verify_result", "verified_commit"} <= names
                ):
                    run.error(
                        "inconsistent",
                        path,
                        f"the workflow requires verification, but collection {collection.id} does not define "
                        "verify_result and verified_commit (keel upgrade adds them to the work collections)",
                    )
        for move in workflow.moves:
            for rule in move.rules:
                if rule.type != "require_related" or rule.collection is None:
                    continue
                target = collections.get(rule.collection)
                if target is None:
                    run.error(
                        "missing",
                        path,
                        f"a rule names collection {rule.collection}, which does not exist",
                    )
                elif rule.field not in {f.name for f in target.fields}:
                    run.error(
                        "inconsistent",
                        path,
                        f"a rule uses field {rule.field}, which collection {rule.collection} does not define",
                    )


def _check_item(
    run: _Run,
    path: Path,
    collection: Collection,
    workflow: Workflow | None,
    project: Path,
) -> Item | None:
    document = run.load(path, "item")
    if document is None:
        return None
    item = Item.from_document(document)
    if item.id != path.stem:
        run.error("mismatch", path, "the item id does not match the file name")
    if item.collection != collection.id:
        run.error("mismatch", path, "the item names a different collection than its folder")
    try:
        check_fields(collection, item.fields)
    except ValidationError as error:
        for problem in error.problems:
            run.error("inconsistent", path, problem)
    if item.url is not None and not _is_url(item.url):
        run.error("inconsistent", path, "url: must be an http or https URL")
    if item.last_verified is not None and not _is_date(item.last_verified):
        run.error("inconsistent", path, "last_verified: must be a date (YYYY-MM-DD)")
    if item.state_since is not None and not _is_date(item.state_since):
        run.error("inconsistent", path, "state_since: must be a date (YYYY-MM-DD)")
    if collection.workflow is None:
        if item.state is not None:
            run.error("inconsistent", path, "state: this collection has no workflow")
    elif workflow is not None and item.state not in {s.id for s in workflow.states}:
        run.error("inconsistent", path, "state: not a state of the collection's workflow")
    for name, value in item.fields.items():
        if not isinstance(value, SecretRef):
            continue
        if value.scheme == "keychain":
            if not keychain_has(value.name):
                run.warn("secret", path, f"field {name}: keychain entry {value.name} was not found")
        elif value.name not in run.environ:
            run.warn("secret", path, f"field {name}: environment variable {value.name} is not set")
    if item.path is not None and not (project / item.path).exists():
        run.warn(
            "path",
            path,
            "path: the linked file does not exist (looked for relative to the folder that holds .keel; "
            "if the item came from `keel import docs`, the --root it was imported with is the likely cause)",
        )
    return item


def _check_parents(
    run: _Run, collection: Collection, items: Mapping[str, tuple[Path, Item]]
) -> None:
    for item_id, (path, item) in items.items():
        if item.parent is None:
            continue
        if item.parent not in items:
            run.error(
                "inconsistent",
                path,
                f"parent {item.parent} does not exist in collection {collection.id}",
            )
            continue
        seen = {item_id}
        cursor: str | None = item.parent
        while cursor is not None and cursor in items:
            if cursor in seen:
                run.error("inconsistent", path, "the parent chain forms a cycle")
                break
            seen.add(cursor)
            cursor = items[cursor][1].parent


def _check_connectors(run: _Run) -> None:
    path = run.root / "local" / "connectors.json"
    if carried(run.root):
        run.warn("secret", run.root / "local", WHY)
        return
    if not path.is_file():
        return
    document = run.load(path, "connectors")
    if document is None:
        return
    for name, connector in sorted(document["connectors"].items()):
        reference = connector.get("secret_ref")
        if reference is None:
            continue
        ref = SecretRef.parse(str(reference))
        if ref.scheme == "keychain":
            if not keychain_has(ref.name):
                run.warn(
                    "secret", path, f"connector {name}: keychain entry {ref.name} was not found"
                )
        elif ref.name not in run.environ:
            run.warn(
                "secret", path, f"connector {name}: environment variable {ref.name} is not set"
            )


def diagnose(
    root: str | Path,
    environ: Mapping[str, str] | None = None,
    *,
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
) -> Report:
    """Check the workspace at `root`. Reads only; never raises for a problem in the workspace's files.

    `which` and `home` say where to look for the `keel` command and the user's Claude config; tests pass their own."""
    path = Path(root)
    run = _Run(path, pai.environment() if environ is None else environ)
    config_path = path / Workspace.CONFIG
    if not config_path.is_file():
        run.report.findings.append(
            Finding(
                "error",
                "missing",
                "",
                f"{Workspace.CONFIG} not found: this is not a Keel workspace",
            )
        )
        return run.report
    try:
        version = json.loads(config_path.read_text(encoding="utf-8")).get("schema_version")
        if isinstance(version, int):
            check_format(version)
    except (
        ConflictError
    ) as error:  # a newer or older data format: say what to do, not a schema error
        run.error("format", config_path, str(error))
        return run.report
    except (OSError, ValueError, AttributeError):
        pass  # unreadable or not an object: `load` below reports it
    run.load(config_path, "config")
    project = path.parent if path.name == ".keel" else path

    workflows = _check_workflows(run)
    workflow_files = (
        {p.stem for p in (path / "workflows").glob("*.json")}
        if (path / "workflows").is_dir()
        else set()
    )

    base = path / "collections"
    entries = sorted(e for e in base.iterdir()) if base.is_dir() else []
    loaded: dict[str, tuple[Path, Collection]] = {}
    for entry in entries:
        if not entry.is_dir():
            run.warn("stray", entry, "not a collection folder")
            continue
        run.report.counts["collections"] += 1
        collection_path = entry / "collection.json"
        if not collection_path.is_file():
            run.error("missing", entry, "the folder has no collection.json")
            continue
        document = run.load(collection_path, "collection")
        if document is None:
            continue
        collection = Collection.from_document(document)
        if collection.id != entry.name:
            run.error(
                "mismatch", collection_path, "the collection id does not match its folder name"
            )
        names = [f.name for f in collection.fields]
        if len(names) != len(set(names)):
            run.error("inconsistent", collection_path, "field names must be unique")
        if collection.workflow is not None and collection.workflow not in workflow_files:
            run.error("missing", collection_path, f"workflow {collection.workflow} does not exist")
        loaded[entry.name] = (entry, collection)

    _check_connectors(run)
    for problem in [*wiring_problems(project, which=which, home=home), *asset_problems(project)]:
        run.warn("wiring", None, problem)
    _check_workflow_rules(run, workflows, {name: c for name, (_, c) in loaded.items()})

    for entry, collection in loaded.values():
        items_dir = entry / "items"
        if not items_dir.is_dir():
            continue
        workflow = workflows.get(collection.workflow) if collection.workflow else None
        found: dict[str, tuple[Path, Item]] = {}
        for item_path in run.stray(items_dir):
            run.report.counts["items"] += 1
            item = _check_item(run, item_path, collection, workflow, project)
            if item is not None:
                found[item.id] = (item_path, item)
        _check_parents(run, collection, found)
    try:  # these need a workspace the store can open; a damaged one is already reported above
        opened = Workspace.open(path)
        for problem in project_problems(opened):
            run.warn("project", None, problem)
        for problem in leak_problems(opened):
            run.warn("secret", None, problem)
        for problem in link_problems(opened, datetime.datetime.now(datetime.UTC)):
            run.warn("git", None, problem)
        for problem in private.problems(opened):
            run.warn("git", None, problem)
    except KeelError:
        pass
    for issue in actions.problems(path):
        run.report.findings.append(Finding("warning", issue.code, issue.where, issue.message))
    if slowed := hooks.slow(path):
        named = ", ".join(f"{h['action']} on {h['event']} ({h['average_ms']} ms)" for h in slowed)
        run.warn("hook-slow", None, f"hooks averaging over a second: {named}; see keel hooks")
    recent = logbook.workspace_log(path).count(
        level="error", since_hours=24
    ) + logbook.user_log().count(level="error", since_hours=24)
    if recent:
        run.report.findings.append(
            Finding(
                "warning",
                "log-errors",
                "keel.log",
                f"{recent} error{'s' if recent != 1 else ''} logged in the last day: keel log --level error",
            )
        )
    return run.report
