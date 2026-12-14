"""The Controls page's API: actions, what is running, and skills. Thin handlers over `keel.actions`, `keel.runs`
and `keel.switches`, registered by `server.py`. These are a person's acts, made in their own browser: what is switched
off here, only the person switches back on. Approving names the hash the person was shown, so what they read is what is
approved. Each act is written to the audit log."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from keel import actions, runs, switches
from keel.errors import ConflictError, ValidationError
from keel.tools import Audit

Query = dict[str, list[str]]


def _audit(root: Path, tool: str, name: str, kind: str = "actions") -> None:
    Audit(root / "local" / "audit.jsonl").record(tool, True, kind, name, "ui")


def _id(source: Any, key: str = "id") -> str:
    value = source.get(key) if isinstance(source, dict) else None
    if isinstance(value, list):
        value = value[0] if value else ""
    if not isinstance(value, str) or not value:
        raise ValidationError(f"{key} is needed")
    return value


def _args(body: dict[str, Any]) -> dict[str, str] | None:
    given = body.get("args")
    if given is None:
        return None
    if not isinstance(given, dict) or not all(isinstance(v, str) for v in given.values()):
        raise ValidationError("args are text values")
    return given


def _on(body: dict[str, Any]) -> bool:
    on = body.get("on")
    if not isinstance(on, bool):
        raise ValidationError("on is true or false")
    return on


def _row(row: actions.Listed) -> dict[str, Any]:
    action = row.action
    return {
        "id": row.id,
        "status": row.status,
        "problem": row.problem,
        "title": action.title if action else row.id,
        "description": action.description if action else "",
        "instructions": action.body if action else "",
        "tier": action.tier if action else None,
        "args": list(action.args) if action else [],
        "arg_help": dict(action.arg_help) if action else {},
        "choices": {k: list(v) for k, v in action.choices.items()} if action else {},
        "background": bool(action and action.background),
        "script": bool(action and action.run),
        "listens": list(action.on) if action else [],
        "mode": action.mode if action else None,
        "runs": row.runs,
        "failures": row.failures,
        "last_run": row.last_run,
        "off_by_person": row.off_by_person,
        "runnable": bool(
            row.status == "approved" and action is not None and action.run and not action.on
        ),
    }


def api_actions(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    root = state.workspace().root
    return {
        "actions": [_row(r) for r in actions.listing(root)],
        "runs": [vars(r) for r in runs.listing(root)],
        "skills": [vars(k) for k in switches.skills(root)],
    }


def api_action(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    """What a person reads before approving: the files as they are now, and the hash that approval would cover."""
    root = state.workspace().root
    row = actions.get(root, _id(query))
    document = _row(row)
    if row.action is not None:
        document["review"] = actions.review_text(row.action, limit=400)
        document["sha"] = actions.content_hash(row.action)
        approved = actions.approvals(root).get(row.id, {})
        document["approved"] = approved.get("sha") == document["sha"]
    return document


def api_log(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    return {"text": runs.tail(state.workspace().root, _id(query, "key"))}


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


def api_action_switch(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    action_id = _id(body)
    actions.switch(root, action_id, _on(body), person=True, by="ui")
    _audit(root, "switch_action", action_id)
    return {"ok": True, "status": actions.get(root, action_id).status, "commands": _sync(root)}


def api_action_remove(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    action_id = _id(body)
    removed = actions.remove(root, action_id)  # records its own audit line
    return {"ok": True, "removed": removed, "commands": _sync(root)}


def api_action_run(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """The Run (or Start) button. It is the person's own click, so it is not subject to the agent's outbound switch,
    but only an approved action that is on runs."""
    root = state.workspace().root
    result = actions.run(root, _id(body), _args(body), client="ui")
    return {
        "ok": result.ok,
        "output": result.output,
        "error": result.error,
        "ms": result.duration_ms,
    }


def api_action_stop(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    action_id = _id(body)
    stopped = runs.stop(root, action_id, _args(body))
    if not stopped:
        raise ConflictError(f"{action_id} is not running")
    _audit(root, "stop_action", action_id)
    return {"ok": True, "stopped": stopped}


def api_skill_switch(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    name = _id(body, "name")
    switches.set_skill(root, name, _on(body), person=True, by="ui")
    _audit(root, "switch_skill", name, "skills")
    return {"ok": True}


GET = {"/api/actions": api_actions, "/api/actions/one": api_action, "/api/actions/log": api_log}
POST = {
    "/api/actions/approve": api_action_approve,
    "/api/actions/switch": api_action_switch,
    "/api/actions/remove": api_action_remove,
    "/api/actions/run": api_action_run,
    "/api/actions/stop": api_action_stop,
    "/api/skills/switch": api_skill_switch,
}
# A run can take two minutes: these do not hold up the page's other writes (above all, Stop).
UNLOCKED = frozenset({"/api/actions/run", "/api/actions/stop"})
