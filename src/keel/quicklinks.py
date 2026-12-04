"""Quick links: the places your work lives (stores, internal docs, tools), kept as items of a `links` collection.

A *group* is a top-level entry with no address; its links point at it as their `parent`. A top-level entry (a group or a
lone link) is *pinned* by giving it a number in the `pin` field: that is its position in the sidebar, and it appears in
the agent's briefing so the model knows where things are. Only `http` and `https` addresses are ever offered for
following, and Keel never fetches one. Everything here is plain items, so it is searchable, committed and upgraded like
the rest of the workspace.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from keel.errors import ValidationError
from keel.model import Collection, FieldDef, Item
from keel.store import Workspace

LINKS = "links"
BRIEFING_ENTRIES = 8  # the most pinned entries the briefing names
BRIEFING_CHILDREN = 6
DESCRIPTION_CLIP = 80
NO_PIN = 10**9


def quick_links_collection() -> Collection:
    return Collection(
        LINKS,
        "Quick links",
        "Bookmarks for the places your work lives: stores, internal docs, tools. A group is an entry with no address; "
        "its links point at it as their parent. Pinned entries show in the sidebar and in the agent's briefing, so "
        "give each a short title and a one-line description of what it is and when to use it.",
        view="tree",
        fields=(FieldDef("pin", "number", "Pin position"),),
    )


def has_quick_links(workspace: Workspace) -> bool:
    return any(c.id == LINKS for c in workspace.list_collections(skip_invalid=True))


def install_quick_links(workspace: Workspace) -> None:
    """Create the collection, or add the pin field to one that lacks it. Safe to run again."""
    if has_quick_links(workspace):
        workspace.add_missing_fields(LINKS, quick_links_collection().fields)
    else:
        workspace.create_collection(quick_links_collection())


def safe_url(url: str | None) -> str | None:
    return url if url and url.lower().startswith(("http://", "https://")) else None


def _pin(item: Item) -> int | None:
    value = item.fields.get("pin")
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _view(item: Item) -> dict[str, Any]:
    return {
        "id": item.id,
        "title": item.title,
        "description": item.description[:300],
        "url": safe_url(item.url),
    }


def _items(workspace: Workspace) -> list[Item]:
    return workspace.list_items(LINKS, skip_invalid=True) if has_quick_links(workspace) else []


def _children(items: list[Item], parent: str) -> list[dict[str, Any]]:
    kids = [i for i in items if i.parent == parent]
    kids.sort(key=lambda i: (_pin(i) if _pin(i) is not None else NO_PIN, i.title.lower()))
    return [_view(i) for i in kids]


def entries(workspace: Workspace) -> list[dict[str, Any]]:
    """Every top-level entry with its links and its pin position (None when not pinned): for the manage page."""
    items = _items(workspace)
    tops = [i for i in items if not i.parent]
    tops.sort(key=lambda i: (_pin(i) if _pin(i) is not None else NO_PIN, i.title.lower()))
    return [{**_view(i), "pin": _pin(i), "children": _children(items, i.id)} for i in tops]


def pinned(workspace: Workspace) -> list[dict[str, Any]]:
    """The pinned entries in pin order, each with its links."""
    return [e for e in entries(workspace) if e["pin"] is not None]


def set_pinned(workspace: Workspace, ids: list[str]) -> None:
    """Pin exactly `ids`, in that order (position 1, 2, ...) and unpin every other entry. All or nothing."""
    items = {i.id: i for i in _items(workspace)}
    for item_id in ids:
        if item_id not in items:
            raise ValidationError(f"no such quick link: {item_id}")
        if items[item_id].parent:
            raise ValidationError(
                f"only top-level entries can be pinned; {item_id} is inside a group"
            )
    order = {item_id: n for n, item_id in enumerate(dict.fromkeys(ids), start=1)}
    for item in items.values():
        wanted = order.get(item.id)
        if wanted == _pin(item):
            continue
        fields = {k: v for k, v in item.fields.items() if k != "pin"}
        if wanted is not None:
            fields["pin"] = wanted
        workspace.update_item(replace(item, fields=fields))


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def briefing_lines(workspace: Workspace) -> list[str]:
    """Where things are, for the agent: a group names its links, a lone link gives its one-line description.
    Titles and descriptions only, never an address (the agent asks for those with list_items)."""
    lines = []
    for entry in pinned(workspace)[:BRIEFING_ENTRIES]:
        kids = entry["children"]
        if kids:
            names = ", ".join(k["title"] for k in kids[:BRIEFING_CHILDREN])
            lines.append(
                f"{entry['title']}: {names}{', …' if len(kids) > BRIEFING_CHILDREN else ''}"
            )
        else:
            lines.append(f"{entry['title']} ({_clip(entry['description'], DESCRIPTION_CLIP)})")
    return lines
