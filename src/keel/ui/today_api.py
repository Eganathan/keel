"""What Home shows of the backlog: the todos being worked on, the ones to check, and what was finished lately.
Reading only. The crew's jobs come from the Crew page's own API, so their todos are only marked here."""

from __future__ import annotations

import datetime
from typing import Any

from keel import crew, improve
from keel.errors import NotFoundError
from keel.gitinfo import run_git
from keel.projects import belongs_to, check_project, project_paths

LATELY = 12  # finished todos listed, newest first
FIELDS = {"in-progress": "doing", "testing": "check", "done": "finished"}


def _name(ws: Any) -> str:
    """What to call the owner: the first word of the name git signs their commits with, on this machine only."""
    words = (run_git(ws.root, "config", "user.name") or "").split()
    return words[0][:30] if words else ""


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
        return {**found, "any": False, "name": _name(ws), "counts": {}}
    week = (datetime.datetime.now().astimezone() - datetime.timedelta(days=7)).isoformat()
    counts = {"open": 0, "doing": 0, "check": 0, "week": 0}
    for item in items:
        if not project or belongs_to(item, project, paths):
            counts["open"] += item.state == "open"
            counts["week"] += item.state == "done" and str(item.state_since or "") >= week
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
    counts |= {"doing": len(found["doing"]), "check": len(found["check"])}
    found["finished"] = found["finished"][:LATELY]
    spent = improve.spending(ws, project)
    if spent and spent["spike"]:
        titles = {item.id: item.title for item in items}
        spent["spike"]["title"] = titles.get(spent["spike"]["task"], spent["spike"]["task"])
    return {
        **found,
        "any": bool(items),
        "name": _name(ws),
        "counts": counts,
        "spent": spent,
    }


GET = {"/api/today": api_today}
