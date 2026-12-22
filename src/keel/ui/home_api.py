"""The Setup page's "where the workspace lives" and "save and sync" API: thin handlers over `keel.private` and
`keel.sync`, the same code the terminal uses. A click on the page is the person's own yes, as it is for the agent
files; there is no tool for any of this, so an agent cannot reach it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from keel import private, sync
from keel.errors import ConflictError, ValidationError
from keel.store import Workspace
from keel.tools import Audit

Query = dict[str, list[str]]


def _audit(ws: Workspace, what: str, ok: bool = True) -> None:
    Audit(ws.root / "local" / "audit.jsonl").record(what, ok, None, None, "ui")


def _flag(query: Query, name: str, default: bool = True) -> bool:
    value = (query.get(name) or [""])[0]
    return default if value == "" else value not in ("0", "false", "no")


def _status_doc(state: sync.Status) -> dict[str, Any]:
    return {
        "problem": state.problem,
        "branch": state.branch,
        "remote": state.remote,
        "changed": state.changed,
        "ahead": state.ahead,
        "behind": state.behind,
    }


def api_home(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    here = private.layout(ws)
    doc: dict[str, Any] = {
        "applies": here.applies,
        "own_repo": here.own_repo,
        "hidden": here.hidden,
        "tracked": len(here.tracked),
        "remote": here.remote,
        "choice": here.choice,
        "settled": here.settled,
        "plan": None,
        "sync": None,
    }
    if here.applies and not (here.own_repo and here.hidden):
        the_plan = private.plan(ws, agent_files=_flag(query, "agent_files"))
        doc["plan"] = {
            "lines": the_plan.lines(),
            "hide": list(the_plan.hide),
            "untrack": len(the_plan.untrack),
        }
    if here.own_repo:
        doc["sync"] = _status_doc(sync.status(ws))
    return doc


def api_home_apply(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    choice = body.get("choice")
    if choice == private.PROJECT:
        notes = [private.keep_in_project(ws)]
    elif choice == private.SEPARATE:
        remote = str(body.get("remote") or "").strip() or None
        the_plan = private.plan(ws, agent_files=bool(body.get("agent_files", True)))
        notes = private.apply(ws, the_plan, remote=remote, untrack=bool(body.get("untrack")))
    else:
        raise ValidationError("choice must be 'project' or 'separate'")
    _audit(ws, "workspace_home")
    return {"ok": True, "notes": notes}


def api_home_clone(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """A new machine: works before there is a workspace, which is the point."""
    if state.exists:
        raise ConflictError("a workspace already exists here")
    url = str(body.get("url") or "").strip()
    if not url:
        raise ValidationError("an address is needed")
    folder: Path = state.create_in
    return {
        "ok": True,
        "notes": private.clone(folder, url, agent_files=bool(body.get("agent_files", True))),
    }


def api_sync_save(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    saved = sync.save(ws, str(body.get("message") or "") or None)
    _audit(ws, "workspace_save")
    return {"committed": saved.committed, "message": saved.message, "files": saved.files}


def api_sync_preview(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    seen = sync.preview(state.workspace())
    return {
        "status": _status_doc(seen.status),
        "lines": seen.lines(),
        "incoming": seen.incoming,
        "actions_in": seen.actions_in,
        "refused": seen.refused,
    }


def api_sync_run(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    try:
        notes = sync.run(ws, push=bool(body.get("push", True)))
    except ConflictError:
        _audit(ws, "workspace_sync", False)
        raise
    _audit(ws, "workspace_sync")
    return {"ok": True, "notes": notes}


GET = {"/api/setup/home": api_home, "/api/sync/preview": api_sync_preview}
POST = {
    "/api/setup/home": api_home_apply,
    "/api/setup/home/clone": api_home_clone,
    "/api/sync/save": api_sync_save,
    "/api/sync/run": api_sync_run,
}
