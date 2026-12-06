"""The Actions page's API: thin handlers over `keel.actions`, registered by `server.py`. Approving, switching off and
removing are a person's acts, made in their own browser; no tool an agent can call reaches them. Approving names the
hash the person was shown, so what they read is what is approved. Each act is written to the audit log."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from keel import actions
from keel.errors import ConflictError, ValidationError
from keel.tools import Audit

Query = dict[str, list[str]]


def _audit(root: Path, tool: str, action_id: str, ok: bool = True) -> None:
    Audit(root / "local" / "audit.jsonl").record(tool, ok, "actions", action_id, "ui")


def _id(source: Any) -> str:
    value = source.get("id") if isinstance(source, dict) else None
    if isinstance(value, list):
        value = value[0] if value else ""
    if not isinstance(value, str) or not value:
        raise ValidationError("an action id is needed")
    return value


def _row(row: actions.Listed) -> dict[str, Any]:
    action = row.action
    return {
        "id": row.id,
        "status": row.status,
        "problem": row.problem,
        "title": action.title if action else row.id,
        "description": action.description if action else "",
        "tier": action.tier if action else None,
        "args": list(action.args) if action else [],
        "listens": list(action.on) if action else [],
        "mode": action.mode if action else None,
        "runs": row.runs,
        "failures": row.failures,
        "last_run": row.last_run,
        "runnable": bool(
            row.status == "approved" and action is not None and not action.on and not action.args
        ),
    }


def api_actions(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    root = state.workspace().root
    return {"actions": [_row(r) for r in actions.listing(root)]}


def api_action(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    """What a person reads before approving: the files as they are now, and the hash that approval would cover."""
    root = state.workspace().root
    row = actions.get(root, _id(query))
    document = _row(row)
    if row.action is not None:
        document["review"] = actions.review_text(row.action, limit=400)
        document["sha"] = actions.content_hash(row.action)
    return document


def _sync(root: Path) -> list[str]:
    return actions.sync_commands(root, actions.project_of(root))


def api_action_approve(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    action_id = _id(body)
    row = actions.get(root, action_id)
    if row.action is None or body.get("sha") != actions.content_hash(row.action):
        raise ConflictError(
            "the action changed since you opened it: read it again before approving"
        )
    actions.approve(root, action_id, by="ui")
    _audit(root, "approve_action", action_id)
    return {"ok": True, "commands": _sync(root)}


def api_action_revoke(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    action_id = _id(body)
    changed = actions.revoke(root, action_id)
    _audit(root, "revoke_action", action_id)
    return {"ok": True, "was_approved": changed, "commands": _sync(root)}


def api_action_remove(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    action_id = _id(body)
    removed = actions.remove(root, action_id)  # records its own audit line
    return {"ok": True, "removed": removed, "commands": _sync(root)}


def api_action_run(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """A button: run an approved action that takes no arguments. It is the person's own click, so it is not
    subject to the agent's outbound switch, but only an approved action runs."""
    root = state.workspace().root
    result = actions.run(root, _id(body), client="ui")
    return {
        "ok": result.ok,
        "output": result.output,
        "error": result.error,
        "ms": result.duration_ms,
    }


GET = {"/api/actions": api_actions, "/api/actions/one": api_action}
POST = {
    "/api/actions/approve": api_action_approve,
    "/api/actions/revoke": api_action_revoke,
    "/api/actions/remove": api_action_remove,
    "/api/actions/run": api_action_run,
}
