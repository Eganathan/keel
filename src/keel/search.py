"""Search across collections. Plain substring matching, ranked; no external engine.

Every word of the query must appear somewhere in an item (title, tags, description, url, path or a field
value). A title match counts most, then tags, then the description, then everything else. Secret fields are
never searched and are always shown masked. In a collection marked `sensitive` the field values are not
searched at all and are all shown masked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from keel.errors import ValidationError
from keel.model import Collection, Item
from keel.projects import belongs_to, check_project, project_paths
from keel.secrets import MASK, SecretRef
from keel.store import Workspace

WEIGHTS = {"title": 10, "tags": 5, "description": 2, "other": 1}


@dataclass(frozen=True)
class SearchHit:
    collection: str
    id: str
    title: str
    description: str
    score: int
    fields: dict[str, Any]


def _other_text(item: Item, collection: Collection) -> str:
    parts = [item.url or "", item.path or ""]
    if not collection.sensitive:
        for value in item.fields.values():
            if isinstance(value, SecretRef):
                continue
            parts.append(" ".join(value) if isinstance(value, list) else str(value))
    return " ".join(parts).lower()


def search(
    workspace: Workspace,
    query: str,
    *,
    collection: str | None = None,
    project: str | None = None,
    limit: int = 20,
) -> list[SearchHit]:
    terms = query.lower().split()
    if not terms:
        raise ValidationError("empty search", ["type at least one word"])
    if limit < 1:
        raise ValidationError("invalid limit", ["must be at least 1"])
    collections = (
        [workspace.get_collection(collection)] if collection else workspace.list_collections()
    )
    if project is not None:
        check_project(workspace, project)
    paths = project_paths(workspace)
    hits: list[SearchHit] = []
    for col in collections:
        for item in workspace.list_items(col.id):
            if project is not None and not belongs_to(item, project, paths):
                continue
            texts = {
                "title": item.title.lower(),
                "tags": " ".join(item.tags).lower(),
                "description": item.description.lower(),
                "other": _other_text(item, col),
            }
            everything = " ".join(texts.values())
            if not all(term in everything for term in terms):
                continue
            score = sum(
                WEIGHTS[name] for term in terms for name, text in texts.items() if term in text
            )
            shown = {k: MASK for k in item.fields} if col.sensitive else item.masked_fields()
            hits.append(SearchHit(col.id, item.id, item.title, item.description, score, shown))
    hits.sort(key=lambda h: (-h.score, h.title.lower(), h.collection, h.id))
    return hits[:limit]
