"""What an agent needs to know to use a collection correctly, in one place.

`schema_of` turns collections and their workflows into a plain description: the fields (type, required), the states
with the states each can move to, what each move requires, and a ready-to-adapt `add` example. It is built only from
the workspace's own definitions, so it cannot drift from them, and it holds no item data and no secrets. The
`get_schema` tool, `keel schema`, the agent guide and error messages all use it, so a new thing an agent should know
is added here once.
"""

from __future__ import annotations

from typing import Any

from keel.model import Collection
from keel.store import Workspace
from keel.workflow import Workflow

# Every field type, and how a value of that type is given on the command line. One list: a new type is added here
# and in the collection schema, and everything that explains fields picks it up.
FIELD_TYPES: dict[str, str] = {
    "text": "any text: --field name=value",
    "url": "an http or https address: --field name=https://example.com",
    "path": "a file path inside the project: --field name=docs/readme.md",
    "number": "a number: --field name=3",
    "date": "a date, YYYY-MM-DD: --field name=2026-01-31",
    "tags": "comma-separated words: --field name=a,b",
    "secret": "a reference, never a value: --secret name=env:VARIABLE",  # secret-scan: allow
}

# The properties every item has, besides its collection's own fields.
ITEM_PROPERTIES: tuple[str, ...] = (
    "id",
    "title",
    "description",
    "parent",
    "url",
    "path",
    "tags",
    "last_verified",
    "state",
)


def _example(collection: Collection) -> dict[str, Any]:
    item_id = f"my-{collection.id}"[:40].rstrip("-")
    tool: dict[str, Any] = {
        "collection": collection.id,
        "id": item_id,
        "title": "A short title",
        "description": "What this is and when to use it, so someone reading it cold understands.",
    }
    cli = [
        f"keel add {collection.id} {item_id}",
        '--title "A short title"',
        '--description "What this is"',
    ]
    values: dict[str, Any] = {}
    for f in collection.fields:
        if not f.required:
            continue
        if f.type == "secret":
            values[f.name] = {"secret_ref": "env:NAME"}
            cli.append(f"--secret {f.name}=env:NAME")
        elif f.type == "number":
            values[f.name] = 1
            cli.append(f"--field {f.name}=1")
        elif f.type == "tags":
            values[f.name] = ["a"]
            cli.append(f"--field {f.name}=a")
        else:
            values[f.name] = "…"
            cli.append(f"--field {f.name}=…")
    if values:
        tool["fields"] = values
    return {"tool": tool, "cli": " ".join(cli)}


def _flow_view(flow: Workflow) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    states = [
        {
            "id": s.id,
            "title": s.title,
            "initial": s.initial,
            "final": s.final,
            "next": flow.next_states(s.id),
        }
        for s in flow.states
    ]
    moves = [
        {"from": m.from_state, "to": m.to, "requires": [r.describe() for r in m.rules]}
        for m in flow.moves
    ]
    return states, moves


def collection_schema(workspace: Workspace, collection: Collection) -> dict[str, Any]:
    states: list[dict[str, Any]] = []
    moves: list[dict[str, Any]] = []
    if collection.workflow:
        states, moves = _flow_view(workspace.get_workflow(collection.workflow))
    return {
        "id": collection.id,
        "title": collection.title,
        "description": collection.description,
        "view": collection.view,
        "sensitive": collection.sensitive,
        "fields": [
            {"name": f.name, "type": f.type, "label": f.label or f.name, "required": f.required}
            for f in collection.fields
        ],
        "workflow": collection.workflow,
        "states": states,
        "moves": moves,
        "example": _example(collection),
    }


def schema_of(workspace: Workspace, collection_id: str | None = None) -> dict[str, Any]:
    """The schema of one collection (by id or title) or of all of them."""
    if collection_id is None:
        chosen = workspace.list_collections()
    else:
        chosen = [workspace.get_collection(workspace.resolve_collection(collection_id))]
    return {
        "item_properties": list(ITEM_PROPERTIES),
        "field_types": dict(FIELD_TYPES),
        "collections": [collection_schema(workspace, c) for c in chosen],
    }
