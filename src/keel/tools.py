"""The tools an agent can call, independent of any protocol.

Each tool is defined by a file in `spec/mcp/` (name, description, tier, hints, input schema); this module
implements them over a Workspace. The MCP server is only a thin adapter on top, so the protocol library can
change without touching the tools.

Rules every tool follows: secret fields are shown masked; every result and error is scrubbed; a read-only
toolbox refuses write tools; each write call is recorded in `local/audit.jsonl` (never with values).
"""

from __future__ import annotations

import datetime
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from keel.briefing import briefing
from keel.discover import discover
from keel.doctor import diagnose
from keel.errors import ConflictError, KeelError
from keel.freshness import project_of_item
from keel.gitinfo import head
from keel.model import Collection, Item
from keel.projects import (
    belongs_to,
    check_project,
    project_dir,
    project_of_folder,
    project_paths,
)
from keel.scrub import Scrubber
from keel.search import search
from keel.secrets import MASK
from keel.spec import mcp_dir, validate, validate_with
from keel.store import Workspace
from keel.workflow import Workflow

LIST_LIMIT = 50
LIST_MAX = 100
SEARCH_LIMIT = 50


class ToolError(KeelError):
    """A tool call failed. The message is safe to show to a model: scrubbed and value-free."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    tier: str
    annotations: Mapping[str, bool]
    input_schema: Mapping[str, Any]


def load_specs() -> dict[str, ToolSpec]:
    specs: dict[str, ToolSpec] = {}
    for path in sorted(mcp_dir().glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        validate("tool", document)
        specs[document["name"]] = ToolSpec(
            document["name"],
            document["description"],
            document["tier"],
            document["annotations"],
            document["input_schema"],
        )
    return specs


def item_view(item: Item, collection: Collection) -> dict[str, Any]:
    """An item as an agent may see it: secret references masked; in a sensitive collection all fields masked."""
    fields = {k: MASK for k in item.fields} if collection.sensitive else item.masked_fields()
    view: dict[str, Any] = {
        "id": item.id,
        "collection": item.collection,
        "title": item.title,
        "description": item.description,
    }
    for key in ("parent", "url", "path", "last_verified", "state"):
        value = getattr(item, key)
        if value is not None:
            view[key] = value
    if item.tags:
        view["tags"] = list(item.tags)
    if fields:
        view["fields"] = fields
    return view


def _workflow_view(workflow: Workflow) -> dict[str, Any]:
    return workflow.to_document() | {"initial": workflow.initial.id}


def _collection_view(collection: Collection, items: int | None = None) -> dict[str, Any]:
    view = collection.to_document()
    view.pop("schema_version", None)
    if items is not None:
        view["items"] = items
    return view


class Audit:
    """Append-only record of write calls. Holds the tool, the target and the outcome, never a value."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def record(
        self, tool: str, ok: bool, collection: str | None, item: str | None, client: str
    ) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "tool": tool,
            "ok": ok,
            "collection": collection,
            "item": item,
            "client": client,
        }
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


class Toolbox:
    def __init__(self, workspace: Workspace, *, read_only: bool = False, client: str = "") -> None:
        self.workspace = workspace
        self.read_only = read_only
        self.client = client
        self.specs = load_specs()
        self._scrubber = Scrubber(workspace)
        self._audit = Audit(workspace.root / "local" / "audit.jsonl")
        self._validators = {
            n: Draft202012Validator(dict(s.input_schema)) for n, s in self.specs.items()
        }
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            name: getattr(self, f"_tool_{name}") for name in self.specs
        }

    def tools(self) -> list[ToolSpec]:
        """The tools this toolbox offers: all of them, or only the read tools when read-only."""
        return [s for s in self.specs.values() if not (self.read_only and s.tier != "read")]

    def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        spec = self.specs.get(name)
        if spec is None:
            raise ToolError(f"unknown tool: {self._scrubber.text(name)}")
        if spec.tier != "read" and self.read_only:
            raise ToolError(f"{name} is not available: this server is read-only")
        args = dict(arguments or {})
        try:
            validate_with(self._validators[name], args, f"arguments of {name}")
            result = self._handlers[name](args)
        except KeelError as error:
            self._record(spec, args, ok=False)
            raise ToolError(self._scrubber.text(str(error))) from error
        except Exception as error:  # a bug, not a user mistake: say so without exposing details
            self._record(spec, args, ok=False)
            raise ToolError(f"{name} failed unexpectedly ({type(error).__name__})") from error
        self._record(spec, args, ok=True)
        if spec.tier != "read":
            self._scrubber.refresh()
        return self._scrubber.scrub(result)

    def _record(self, spec: ToolSpec, args: Mapping[str, Any], *, ok: bool) -> None:
        if spec.tier == "read":
            return
        collection, item = args.get("collection"), args.get("id")
        self._audit.record(
            spec.name,
            ok,
            collection if isinstance(collection, str) else None,
            item if isinstance(item, str) else None,
            self.client,
        )

    # -- read tools -----------------------------------------------------------------------------------

    def _tool_get_context(self, _: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspace
        return {
            "workspace": ws.config["name"],
            "collections": [
                _collection_view(c, len(ws.list_items(c.id))) for c in ws.list_collections()
            ],
            "workflows": [_workflow_view(w) for w in ws.list_workflows()],
        }

    def _tool_list_collections(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"collections": [_collection_view(c) for c in self.workspace.list_collections()]}

    def _tool_list_workflows(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"workflows": [_workflow_view(w) for w in self.workspace.list_workflows()]}

    def _tool_list_items(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        items = self.workspace.list_items(collection.id)
        if "parent" in args:
            items = [i for i in items if i.parent == args["parent"]]
        if args.get("roots_only"):
            items = [i for i in items if i.parent is None]
        if "state" in args:
            items = [i for i in items if i.state == args["state"]]
        if "project" in args:
            check_project(self.workspace, args["project"])
            paths = project_paths(self.workspace)
            items = [i for i in items if belongs_to(i, args["project"], paths)]
        limit = min(args.get("limit", LIST_LIMIT), LIST_MAX)
        return {
            "items": [item_view(i, collection) for i in items[:limit]],
            "total": len(items),
            "truncated": len(items) > limit,
        }

    def _tool_get_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        return item_view(self.workspace.get_item(collection.id, args["id"]), collection)

    def _tool_briefing(self, args: dict[str, Any]) -> dict[str, Any]:
        project: str | None = args.get("project")
        inferred = False
        if project is not None:
            check_project(self.workspace, project)
        elif not args.get("all_projects"):
            project = project_of_folder(self.workspace, Path(os.getcwd()))
            inferred = project is not None
        return briefing(self.workspace, project, inferred=inferred)

    def _tool_discover(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"candidates": [c.to_document() for c in discover(self.workspace)]}

    def _tool_doctor(self, _: dict[str, Any]) -> dict[str, Any]:
        return diagnose(self.workspace.root).to_document()

    def _tool_search(self, args: dict[str, Any]) -> dict[str, Any]:
        hits = search(
            self.workspace,
            args["query"],
            collection=args.get("collection"),
            project=args.get("project"),
            limit=min(args.get("limit", SEARCH_LIMIT), SEARCH_LIMIT),
        )
        return {
            "hits": [
                {
                    "collection": h.collection,
                    "id": h.id,
                    "title": h.title,
                    "description": h.description,
                    "score": h.score,
                    "fields": h.fields,
                }
                for h in hits
            ],
            "count": len(hits),
        }

    # -- write tools ----------------------------------------------------------------------------------

    def _tool_add_collection(self, args: dict[str, Any]) -> dict[str, Any]:
        document = {"schema_version": 0, **args}
        validate("collection", document)
        created = self.workspace.create_collection(Collection.from_document(document))
        return _collection_view(created, 0)

    def _tool_add_item(self, args: dict[str, Any]) -> dict[str, Any]:
        document = {"schema_version": 0, **args}
        validate("item", document)
        collection = self.workspace.get_collection(args["collection"])
        stored = self.workspace.add_item(Item.from_document(document))
        return item_view(stored, collection)

    def _tool_update_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        document = self.workspace.get_item(collection.id, args["id"]).to_document()
        for key in ("title", "description", "parent", "url", "path", "tags", "last_verified"):
            if key in args:
                if args[key] is None:
                    document.pop(key, None)
                else:
                    document[key] = args[key]
        if "fields" in args:
            document["fields"] = {**document.get("fields", {}), **args["fields"]}
        validate("item", document)
        return item_view(self.workspace.update_item(Item.from_document(document)), collection)

    def _tool_mark_verified(self, args: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspace
        collection = ws.get_collection(args["collection"])
        if "verified_commit" not in {f.name for f in collection.fields}:
            raise ConflictError(
                f"collection {collection.id} has no verified_commit field: run `keel preset tracker` to add it"
            )
        item = ws.get_item(collection.id, args["id"])
        paths = project_paths(ws)
        project = project_of_item(item, paths)
        if project is None:
            raise ConflictError(
                "this item is not tied to a project: set its project field, or give it a path inside a project folder"
            )
        commit = head(project_dir(ws) / paths[project])
        if commit is None:
            raise ConflictError(
                f"project {project} is not a git repository, so there is no commit to record"
            )
        updated = replace(
            item,
            fields={**item.fields, "verified_commit": commit},
            last_verified=datetime.date.today().isoformat(),
        )
        return item_view(ws.update_item(updated), collection)

    def _tool_move_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        moved = self.workspace.move(collection.id, args["id"], args["to_state"])
        return item_view(moved, collection)
