"""Changing a collection on its page: its words, how it is shown and its fields. The store refuses what would lose data."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from keel.errors import ValidationError
from keel.model import Collection
from keel.tools import Audit


def api_change(state: Any, _q: Any, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    before = ws.get_collection(str(body.get("id") or ""))
    given = {
        name: body[name] for name in ("title", "description", "view", "fields") if name in body
    }
    try:
        changed = Collection.from_document({**before.to_document(), **given})
    except (KeyError, TypeError, AttributeError) as error:
        raise ValidationError("each field needs a name and a type") from error
    ws.update_collection(replace(changed, id=before.id))
    Audit(ws.root / "local" / "audit.jsonl").record(
        "update_collection", True, before.id, None, "ui"
    )
    return {"id": before.id}


POST = {"/api/collection": api_change}
