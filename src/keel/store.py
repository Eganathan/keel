"""The workspace on disk: collections and items as small JSON files, validated on every read and write.

    workspace/
      keel.config.json
      collections/<id>/collection.json
      collections/<id>/items/<item-id>.json

One file per item keeps git diffs small and merges rare. Writes are atomic (temporary file, then rename).
There is no locking: a workspace has one writer at a time (a person or one agent).
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.model import SCHEMA_VERSION, Collection, FieldDef, FieldValue, Item
from keel.secrets import SecretRef
from keel.spec import validate
from keel.upgrade import check_format
from keel.verification import verification_problem
from keel.workflow import Move, Workflow

_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_TMP_PREFIX = ".tmp-"


def _check_id(kind: str, value: str) -> str:
    if not _ID.match(value):
        raise ValidationError(f"invalid {kind} id", ["use lowercase letters, digits and hyphens"])
    return value


def _write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=_TMP_PREFIX, suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValidationError(f"{path.name} is not valid JSON", [f"line {error.lineno}"]) from error


def _today() -> str:
    return datetime.date.today().isoformat()


def _is_date(text: str) -> bool:
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _is_url(text: str) -> bool:
    parsed = urlparse(text)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _type_problem(kind: str, value: FieldValue) -> str | None:
    """Why `value` does not fit a field of type `kind`, or None. Never repeats the value."""
    if kind == "secret":
        return (
            None
            if isinstance(value, SecretRef)
            else "a secret field must be a secret_ref, not a value"
        )
    if isinstance(value, SecretRef):
        return "only a secret field may hold a secret_ref"
    if kind in {"text", "path"}:
        return None if isinstance(value, str) else "must be text"
    if kind == "url":
        return None if isinstance(value, str) and _is_url(value) else "must be an http or https URL"
    if kind == "number":
        ok = isinstance(value, int | float) and not isinstance(value, bool)
        return None if ok else "must be a number"
    if kind == "date":
        return None if isinstance(value, str) and _is_date(value) else "must be a date (YYYY-MM-DD)"
    if kind == "tags":
        ok = isinstance(value, list) and all(isinstance(tag, str) for tag in value)
        return None if ok else "must be a list of text"
    return f"unknown field type {kind}"


def check_fields(collection: Collection, fields: Mapping[str, FieldValue]) -> None:
    """Raise ValidationError unless `fields` fit the collection's field list."""
    problems: list[str] = []
    definitions = {f.name: f for f in collection.fields}
    for name, value in fields.items():
        definition = definitions.get(name)
        if definition is None:
            problems.append(
                f"fields/{name}: not defined by collection {collection.id} "
                f"(defined: {collection.describe_fields()})"
            )
            continue
        problem = _type_problem(definition.type, value)
        if problem:
            problems.append(f"fields/{name}: {problem}")
    for definition in collection.fields:
        if definition.required and definition.name not in fields:
            problems.append(f"fields/{definition.name}: required by collection {collection.id}")
    if problems:
        raise ValidationError(f"item does not fit collection {collection.id}", problems)


def find_workspace(start: str | Path) -> Path | None:
    """The workspace a command should use: from `start` upward, a folder holding keel.config.json, or one
    holding a hidden `.keel` folder that does. Hidden, so a project's own folders are what people see."""
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        for candidate in (folder, folder / ".keel"):
            if (candidate / Workspace.CONFIG).is_file():
                return candidate
    return None


# Items already read, by file: (modified time, size, inode) and the item. A file that has not changed is not read and
# checked again, which is most of them on any read of a big workspace (a briefing used to read every item several times).
# Items are immutable, so sharing them is safe; a write replaces the file, which changes the stamp.
_ITEMS: dict[Path, tuple[tuple[int, int, int], Item]] = {}


def _stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size, info.st_ino)


class Workspace:
    CONFIG = "keel.config.json"

    DEFAULT_RETENTION_DAYS = 90

    def __init__(self, root: Path, config: dict[str, Any]) -> None:
        self.root = root
        self.config = config
        # Called as hook(phase, item, from_state, to_state) around every state change, "before" (may raise to stop it)
        # and "after". Every way of moving an item ends in `move`, so one hook sees them all. Set by the toolbox.
        self.move_hook: Callable[[str, Item, str, str], None] | None = None

    @property
    def retention_days(self) -> int:
        """Days finished work stays in `now` before it overflows into the changelog (default 90)."""
        return int(self.config.get("retention_days", self.DEFAULT_RETENTION_DAYS))

    def set_retention_days(self, days: int) -> None:
        config = {**self.config, "retention_days": days}
        validate("config", config)
        _write_json(self.root / self.CONFIG, config)
        self.config = config

    @property
    def feedback_repo(self) -> str | None:
        repo = self.config.get("feedback_repo")
        return str(repo) if repo else None

    def set_feedback_repo(self, repo: str | None) -> None:
        config = dict(self.config)
        if repo is None:
            config.pop("feedback_repo", None)
        else:
            config["feedback_repo"] = repo
        validate("config", config)
        _write_json(self.root / self.CONFIG, config)
        self.config = config

    @property
    def capture(self) -> str:
        """`on` (default): finished work an agent did not record is recorded for it when it stops; or `off`."""
        return "off" if self.config.get("capture") == "off" else "on"

    def set_capture(self, mode: str) -> None:
        config = {**self.config, "capture": mode}
        validate("config", config)
        _write_json(self.root / self.CONFIG, config)
        self.config = config

    @property
    def agent_setup(self) -> str:
        """`ask` (default): an agent asks the person before a setup decision; `auto`: it decides and reports."""
        return "auto" if self.config.get("agent_setup") == "auto" else "ask"

    def set_agent_setup(self, mode: str) -> None:
        if mode not in {"ask", "auto"}:
            raise ValidationError("the setup mode is ask or auto")
        config = {**self.config, "agent_setup": mode}
        validate("config", config)
        _write_json(self.root / self.CONFIG, config)
        self.config = config

    @property
    def projects_root(self) -> str | None:
        """The folder whose visible subfolders are all projects, relative to the project folder (or None)."""
        root = self.config.get("projects_root")
        return str(root) if root else None

    @property
    def projects_ignore(self) -> list[str]:
        return [str(name) for name in self.config.get("projects_ignore", [])]

    @property
    def projects_auto(self) -> bool:
        """Whether every folder under the projects root counts as a project without being registered."""
        return bool(self.config.get("projects_root")) and bool(self.config.get("projects_auto"))

    def set_projects(
        self, root: str | None, ignore: Sequence[str] | None = None, auto: bool | None = None
    ) -> None:
        """Set where projects live. `root` must be an existing folder inside the project folder (None clears it
        and the auto switch); the folders under it are suggested as projects, except those in `ignore`, and
        counted as projects without registration when `auto` is true. `ignore` and `auto` are kept as they are
        when not given."""
        config = dict(self.config)
        if root is None:
            config.pop("projects_root", None)
            config.pop("projects_auto", None)
        else:
            base = (self.root.parent if self.root.name == ".keel" else self.root).resolve()
            relative = root.strip().strip("/")
            target = (base / relative).resolve()
            if not relative or Path(root).is_absolute() or not target.is_dir():
                raise ValidationError(
                    "the projects root must be an existing folder inside the project folder"
                )
            if base not in target.parents:
                raise ValidationError("the projects root must be inside the project folder")
            config["projects_root"] = target.relative_to(base).as_posix()
        if ignore is not None:
            config["projects_ignore"] = sorted({name.strip() for name in ignore if name.strip()})
        if auto:
            if not config.get("projects_root"):
                raise ValidationError("set a projects root before turning automatic tracking on")
            config["projects_auto"] = True
        elif auto is False:
            config.pop("projects_auto", None)
        validate("config", config)
        _write_json(self.root / self.CONFIG, config)
        self.config = config

    # -- the workspace itself -------------------------------------------------------------------------

    @classmethod
    def init(cls, root: str | Path, name: str) -> Workspace:
        path = Path(root)
        if (path / cls.CONFIG).exists():
            raise ConflictError(f"{path} is already a Keel workspace")
        config: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "name": name}
        validate("config", config)
        _write_json(path / cls.CONFIG, config)
        (path / "collections").mkdir(exist_ok=True)
        gitignore = path / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(
                "# local-only state: the audit log and, later, secrets\nlocal/\n", encoding="utf-8"
            )
        return cls(path, config)

    @classmethod
    def open(cls, root: str | Path) -> Workspace:
        path = Path(root)
        config_path = path / cls.CONFIG
        if not config_path.is_file():
            raise NotFoundError(f"{path} is not a Keel workspace (no {cls.CONFIG})")
        config = _read_json(config_path)
        if isinstance(config, dict) and isinstance(config.get("schema_version"), int):
            check_format(
                config["schema_version"]
            )  # before the schema, so the message is the useful one
        validate("config", config)
        return cls(path, config)

    # -- collections ----------------------------------------------------------------------------------

    def _collection_dir(self, collection_id: str) -> Path:
        return self.root / "collections" / _check_id("collection", collection_id)

    def create_collection(self, collection: Collection) -> Collection:
        document = collection.to_document()
        validate("collection", document)
        directory = self._collection_dir(collection.id)
        if (directory / "collection.json").exists():
            raise ConflictError(f"collection {collection.id} already exists")
        names = [f.name for f in collection.fields]
        if len(names) != len(set(names)):
            raise ValidationError("invalid collection", ["field names must be unique"])
        if collection.workflow is not None:
            self.get_workflow(collection.workflow)  # NotFoundError when it does not exist
        _write_json(directory / "collection.json", document)
        return collection

    def add_missing_fields(self, collection_id: str, fields: Sequence[FieldDef]) -> list[str]:
        """Add the fields a collection does not have yet (never changes or removes one). Returns their names."""
        collection = self.get_collection(collection_id)
        have = {f.name for f in collection.fields}
        new = [f for f in fields if f.name not in have]
        if not new:
            return []
        document = replace(collection, fields=(*collection.fields, *new)).to_document()
        validate("collection", document)
        _write_json(self._collection_dir(collection_id) / "collection.json", document)
        return [f.name for f in new]

    def update_collection(self, changed: Collection) -> Collection:
        """Change a collection's words, view and fields. Nothing an item holds is lost: a field with values cannot be
        removed or change type, and one that items lack cannot become required."""
        before = self.get_collection(changed.id)
        if (changed.workflow, changed.sensitive) != (before.workflow, before.sensitive):
            raise ConflictError(
                "the states and the sensitive mark of a collection cannot be changed"
            )
        document = changed.to_document()
        validate("collection", document)
        now = {f.name: f for f in changed.fields}
        if len(now) != len(changed.fields):
            raise ValidationError("invalid collection", ["field names must be unique"])
        items = self.list_items(changed.id)
        problems = []
        for old in before.fields:
            new = now.get(old.name)
            used = sum(old.name in item.fields for item in items)
            if used and (new is None or new.type != old.type):
                what = "removed" if new is None else f"made {new.type}"
                problems.append(
                    f"{old.name} is filled in on {used} item(s), so it cannot be {what}"
                )
        needed = {f.name for f in before.fields if f.required}
        for field in changed.fields:
            lack = sum(field.name not in item.fields for item in items)
            if field.required and field.name not in needed and lack:
                problems.append(
                    f"{field.name} is missing on {lack} item(s), so it cannot be required"
                )
        if problems:
            raise ValidationError("the collection was not changed", problems)
        _write_json(self._collection_dir(changed.id) / "collection.json", document)
        return changed

    def resolve_collection(self, name: str) -> str:
        """The id of the collection called `name`: its id, or else its title (ignoring case), so that what a
        briefing shows ("Backlog") can be typed. A name that matches nothing lists the valid ids."""
        known = self.list_collections(skip_invalid=True)
        if any(c.id == name for c in known):
            return name
        wanted = name.strip().casefold()
        titled = [c for c in known if wanted in (c.id.casefold(), c.title.casefold())]
        if len(titled) == 1:
            return titled[0].id
        ids = ", ".join(c.id for c in known) or "none yet"
        shown = name if _ID.match(name) else "with that name"  # never echo arbitrary text back
        raise NotFoundError(
            f"collection {shown} does not exist (known collections: {ids})",
            code="unknown_collection",
            detail={"valid": [c.id for c in known]},
        )

    def get_collection(self, collection_id: str) -> Collection:
        path = self._collection_dir(collection_id) / "collection.json"
        if not path.is_file():
            raise NotFoundError(f"collection {collection_id} does not exist")
        document = _read_json(path)
        validate("collection", document)
        return Collection.from_document(document)

    def list_collections(self, *, skip_invalid: bool = False) -> list[Collection]:
        """All collections. With `skip_invalid`, a collection whose files are broken is left out
        instead of raising (for callers that must keep working on a damaged workspace)."""
        base = self.root / "collections"
        if not base.is_dir():
            return []
        found: list[Collection] = []
        for entry in sorted(base.iterdir()):
            if not (entry / "collection.json").is_file():
                continue
            try:
                found.append(self.get_collection(entry.name))
            except KeelError:
                if not skip_invalid:
                    raise
        return found

    # -- workflows ------------------------------------------------------------------------------------

    def _workflow_path(self, workflow_id: str) -> Path:
        return self.root / "workflows" / f"{_check_id('workflow', workflow_id)}.json"

    def create_workflow(self, workflow: Workflow) -> Workflow:
        document = workflow.to_document()
        validate("workflow", document)
        workflow.check()
        path = self._workflow_path(workflow.id)
        if path.exists():
            raise ConflictError(f"workflow {workflow.id} already exists")
        _write_json(path, document)
        return workflow

    def replace_workflow(self, workflow: Workflow) -> Workflow:
        """Write a changed version of a workflow that exists, checked like a new one."""
        document = workflow.to_document()
        validate("workflow", document)
        workflow.check()
        self.get_workflow(workflow.id)
        _write_json(self._workflow_path(workflow.id), document)
        return workflow

    def get_workflow(self, workflow_id: str) -> Workflow:
        path = self._workflow_path(workflow_id)
        if not path.is_file():
            raise NotFoundError(f"workflow {workflow_id} does not exist")
        document = _read_json(path)
        validate("workflow", document)
        workflow = Workflow.from_document(document)
        workflow.check()
        return workflow

    def list_workflows(self) -> list[Workflow]:
        base = self.root / "workflows"
        if not base.is_dir():
            return []
        return [
            self.get_workflow(p.stem)
            for p in sorted(base.glob("*.json"))
            if not p.name.startswith(_TMP_PREFIX)
        ]

    def _workflow_of(self, collection_id: str) -> Workflow | None:
        workflow_id = self.get_collection(collection_id).workflow
        return None if workflow_id is None else self.get_workflow(workflow_id)

    # -- items ----------------------------------------------------------------------------------------

    def _item_path(self, collection_id: str, item_id: str) -> Path:
        return self._collection_dir(collection_id) / "items" / f"{_check_id('item', item_id)}.json"

    def item_file(self, collection_id: str, item_id: str) -> Path:
        """Where an item is kept (the id is checked)."""
        return self._item_path(collection_id, item_id)

    def _read_item(self, path: Path) -> Item:
        stamp = _stamp(path)  # taken before the read, so a change in between is picked up next time
        cached = _ITEMS.get(path)
        if stamp is not None and cached is not None and cached[0] == stamp:
            return cached[1]
        item = self._load_item(path)
        if stamp is not None:
            if len(_ITEMS) > 20000:
                _ITEMS.clear()
            _ITEMS[path] = (stamp, item)
        return item

    def _load_item(self, path: Path) -> Item:
        document = _read_json(path)
        try:
            validate("item", document)
        except ValidationError as error:
            raise ValidationError(f"{path.name} is invalid", error.problems) from error
        return Item.from_document(document)

    def list_items(self, collection_id: str, *, skip_invalid: bool = False) -> list[Item]:
        """All items of a collection. With `skip_invalid`, a broken item file is left out instead of raising."""
        self.get_collection(collection_id)
        directory = self._collection_dir(collection_id) / "items"
        if not directory.is_dir():
            return []
        paths = sorted(p for p in directory.glob("*.json") if not p.name.startswith(_TMP_PREFIX))
        items: list[Item] = []
        for path in paths:
            try:
                items.append(self._read_item(path))
            except KeelError:
                if not skip_invalid:
                    raise
        return items

    def get_item(self, collection_id: str, item_id: str) -> Item:
        path = self._item_path(collection_id, item_id)
        if not path.is_file():
            raise NotFoundError(f"item {item_id} does not exist in collection {collection_id}")
        return self._read_item(path)

    def roots(self, collection_id: str) -> list[Item]:
        return [i for i in self.list_items(collection_id) if i.parent is None]

    def children(self, collection_id: str, parent_id: str) -> list[Item]:
        return [i for i in self.list_items(collection_id) if i.parent == parent_id]

    def _validate_item(self, item: Item, others: Mapping[str, Item]) -> None:
        validate("item", item.to_document())
        collection = self.get_collection(item.collection)
        check_fields(collection, item.fields)
        problems: list[str] = []
        if item.url is not None and not _is_url(item.url):
            problems.append("url: must be an http or https URL")
        if item.last_verified is not None and not _is_date(item.last_verified):
            problems.append("last_verified: must be a date (YYYY-MM-DD)")
        if item.state_since is not None and not _is_date(item.state_since):
            problems.append("state_since: must be a date (YYYY-MM-DD)")
        workflow = self._workflow_of(item.collection)
        if workflow is None and item.state is not None:
            problems.append("state: this collection has no workflow")
        if workflow is not None and item.state not in {s.id for s in workflow.states}:
            problems.append("state: not a state of the collection's workflow")
        if problems:
            raise ValidationError("invalid item", problems)
        if item.parent is not None:
            if item.parent == item.id:
                raise ConflictError("an item cannot be its own parent")
            if item.parent not in others:
                raise ConflictError(
                    f"parent {item.parent} does not exist in collection {item.collection}"
                )
            seen = {item.id}
            cursor: str | None = item.parent
            while cursor is not None:
                if cursor in seen:
                    raise ConflictError("the parent chain would form a cycle")
                seen.add(cursor)
                cursor = others[cursor].parent if cursor in others else None

    def _prepare(self, item: Item, keep_state: bool) -> Item:
        """The item as it will be stored: a new item starts in its workflow's initial state.

        With `keep_state` (importers only, to bring in history) a state that is already set is kept;
        it must still be a state of the workflow, which `_validate_item` checks.
        """
        workflow = self._workflow_of(item.collection)
        if workflow is None:
            return item
        if keep_state and item.state is not None:
            return item if item.state_since else replace(item, state_since=_today())
        if item.state not in (None, workflow.initial.id):
            raise ConflictError("a new item starts in the initial state; change it with move()")
        return replace(item, state=workflow.initial.id, state_since=_today())

    def check_item(
        self, item: Item, *, keep_state: bool = False, pending: Mapping[str, Item] | None = None
    ) -> Item:
        """Run every check `add_item` or `update_item` would run, without writing. Returns the prepared item.
        `pending` are items a dry run has accepted but not written, so a child can name a parent from the same run."""
        others = {**(pending or {}), **{i.id: i for i in self.list_items(item.collection)}}
        prepared = self._prepare(item, keep_state)
        self._validate_item(
            prepared, {**others, prepared.id: prepared} if prepared.id in others else others
        )
        return prepared

    def add_item(self, item: Item, *, keep_state: bool = False) -> Item:
        others = {i.id: i for i in self.list_items(item.collection)}
        if item.id in others:
            raise ConflictError(f"item {item.id} already exists in collection {item.collection}")
        item = self._prepare(item, keep_state)
        self._validate_item(item, others)
        _write_json(self._item_path(item.collection, item.id), item.to_document())
        return item

    def update_item(self, item: Item, *, keep_state: bool = False) -> Item:
        others = {i.id: i for i in self.list_items(item.collection)}
        if item.id not in others:
            raise NotFoundError(f"item {item.id} does not exist in collection {item.collection}")
        if not keep_state and item.state != others[item.id].state:
            raise ConflictError("the state changes only through move(), so its rules are checked")
        # The updated item replaces the stored one, so a parent chain through its children is seen as a cycle.
        self._validate_item(item, {**others, item.id: item})
        _write_json(self._item_path(item.collection, item.id), item.to_document())
        return item

    def _rule_problems(self, item: Item, move: Move) -> list[str]:
        problems: list[str] = []
        for rule in move.rules:
            if rule.type == "require_field":
                if item.fields.get(rule.field) in (None, "", []):
                    problems.append(rule.describe())
            elif rule.type == "require_related" and rule.collection is not None:
                try:
                    related = self.list_items(rule.collection)
                except NotFoundError:
                    related = []
                if not any(other.fields.get(rule.field) == item.id for other in related):
                    problems.append(rule.describe())
            elif rule.type == "require_verified":
                problem = verification_problem(self, item)
                if problem:
                    problems.append(rule.message or problem)
            elif rule.type not in {
                "require_field",
                "require_related",
            }:  # fail closed on a rule from a newer Keel
                problems.append(
                    f"rule type {rule.type} is not supported by this Keel: upgrade Keel"
                )
        return problems

    def move(self, collection_id: str, item_id: str, to_state: str) -> Item:
        """Move an item to another state, if its workflow allows it and every rule of the move holds."""
        item = self.get_item(collection_id, item_id)
        workflow = self._workflow_of(collection_id)
        if workflow is None:
            raise ConflictError(f"collection {collection_id} has no workflow")
        if to_state not in {s.id for s in workflow.states}:
            raise ValidationError(
                "unknown state",
                [f"{to_state} is not a state of {workflow.id}"],
                code="unknown_state",
                detail={"valid": [s.id for s in workflow.states]},
            )
        current = item.state or workflow.initial.id
        move = workflow.find_move(current, to_state)
        if move is None:
            allowed = workflow.next_states(current)
            raise ConflictError(
                f"workflow {workflow.id} does not allow moving from {current} to {to_state} "
                f"(from {current} you can move to: {', '.join(allowed) or 'none'})",
                code="move_not_allowed",
                detail={"from": current, "to": to_state, "allowed": list(allowed)},
            )
        problems = self._rule_problems(item, move)
        if problems:
            raise ConflictError(
                f"cannot move {item_id} to {to_state}: " + "; ".join(problems),
                code="rule_failed",
                detail={"to": to_state, "unmet": problems},
            )
        moved = replace(item, state=to_state, state_since=_today())
        if self.move_hook is not None:
            self.move_hook("before", item, current, to_state)
        _write_json(self._item_path(collection_id, item_id), moved.to_document())
        if self.move_hook is not None:
            self.move_hook("after", moved, current, to_state)
        return moved

    def move_through(self, collection_id: str, item_id: str, to_state: str) -> Item:
        """Move an item to `to_state` by the shortest run of allowed moves, checking every rule on the way (for
        recording work that is already done). All or nothing: if a step is refused the item is put back as it was."""
        item = self.get_item(collection_id, item_id)
        workflow = self._workflow_of(collection_id)
        if workflow is None:
            raise ConflictError(f"collection {collection_id} has no workflow")
        if to_state not in {s.id for s in workflow.states}:
            raise ValidationError("unknown state", [f"{to_state} is not a state of {workflow.id}"])
        current = item.state or workflow.initial.id
        steps = workflow.path(current, to_state)
        if steps is None:
            options = ", ".join(workflow.next_states(current)) or "none"
            raise ConflictError(
                f"there is no way to move from {current} to {to_state} in workflow {workflow.id} "
                f"(from {current} you can move to: {options})"
            )
        moved, previous = item, current
        for step in steps:
            try:
                moved = self.move(collection_id, item_id, step)
            except KeelError as error:
                _write_json(self._item_path(collection_id, item_id), item.to_document())
                raise ConflictError(
                    f"stopped at {previous} → {step}: {error}; nothing was changed"
                ) from error
            previous = step
        return moved

    def delete_item(self, collection_id: str, item_id: str, *, cascade: bool = False) -> list[str]:
        """Delete an item. With sub-items it refuses unless `cascade` is True. Returns the deleted ids."""
        items = {i.id: i for i in self.list_items(collection_id)}
        if item_id not in items:
            raise NotFoundError(f"item {item_id} does not exist in collection {collection_id}")
        order: list[str] = []

        def walk(current: str) -> None:
            for child in sorted(i.id for i in items.values() if i.parent == current):
                walk(child)
            order.append(current)

        walk(item_id)
        descendants = [i for i in order if i != item_id]
        if descendants and not cascade:
            raise ConflictError(
                f"item {item_id} has {len(descendants)} sub-item(s): {', '.join(descendants)}; "
                "pass cascade=True to delete them too"
            )
        for deleted in order:  # children first, the item last
            self._item_path(collection_id, deleted).unlink()
        return order
