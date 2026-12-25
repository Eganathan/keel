"""What Home shows of the backlog: the todos being worked on, the ones to check, and what was finished lately.
Reading only. The crew's jobs come from the Crew page's own API, so their todos are only marked here."""

from __future__ import annotations

from typing import Any

from keel import crew
from keel.errors import NotFoundError
from keel.projects import belongs_to, check_project, project_paths

LATELY = 12  # finished todos listed, newest first
FIELDS = {"in-progress": "doing", "testing": "check", "done": "finished"}


def api_today(state: Any, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    project = (query.get("project") or [""])[0]
    if project:
        check_project(ws, project)
    paths = project_paths(ws)
    found: dict[str, list[dict[str, Any]]] = {name: [] for name in FIELDS.values()}
    try:
        items = ws.list_items(crew.TODOS, skip_invalid=True)
    except NotFoundError:  # a workspace without todos
        return {**found, "any": False}
    for item in items:
        if item.state in FIELDS and (not project or belongs_to(item, project, paths)):
            found[FIELDS[item.state]].append(
                {
                    "id": item.id,
                    "title": item.title,
                    "project": str(item.fields.get("project") or ""),
                    "state": item.state,
                    "since": str(item.state_since or ""),
                    "crew": crew.TAG in item.tags,
                }
            )
    for rows in found.values():
        rows.sort(key=lambda r: str(r["since"]), reverse=True)
    found["finished"] = found["finished"][:LATELY]
    return {**found, "any": bool(items)}


GET = {"/api/today": api_today}
