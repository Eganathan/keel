"""Secrets that were typed into ordinary text. A secret belongs in a reference (`env:NAME`), because titles,
descriptions and addresses are read by agents, shown in the briefing and committed. This finds fields that look like a
key or a token, and says where, without repeating the value."""

from __future__ import annotations

from keel.model import Item
from keel.scrub import looks_like_secret
from keel.secrets import SecretRef
from keel.store import Workspace


def _text_fields(item: Item) -> dict[str, str]:
    fields = {
        "title": item.title,
        "description": item.description,
        "url": item.url or "",
        "path": item.path or "",
    }
    fields.update(
        {
            name: value
            for name, value in item.fields.items()
            if isinstance(value, str) and not isinstance(value, SecretRef)
        }
    )
    return fields


def problems(workspace: Workspace) -> list[str]:
    found = []
    for collection in workspace.list_collections(skip_invalid=True):
        for item in workspace.list_items(collection.id, skip_invalid=True):
            for name, text in _text_fields(item).items():
                if text and looks_like_secret(text):
                    found.append(
                        f"{collection.id}/{item.id}: its {name} looks like it holds a secret; keep secrets as "
                        "references such as env:NAME, and remove this one from the text"
                    )
    return found
