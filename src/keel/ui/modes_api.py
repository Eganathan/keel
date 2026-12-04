"""The Modes page's API: thin handlers over `keel.modes`, registered by `server.py`. Approving, editing, forking and
rejecting are a person's actions; no tool an agent can call reaches them. Each one is written to the audit log."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from keel import modes
from keel.errors import ValidationError
from keel.projects import project_dir
from keel.tools import Audit

Query = dict[str, list[str]]


def _id(source: Any) -> str:
    value = source.get("id") if isinstance(source, dict) else None
    if isinstance(value, list):
        value = value[0] if value else ""
    if not isinstance(value, str) or not value:
        raise ValidationError("a mode id is needed")
    return value


def _audit(root: Path, tool: str, mode_id: str, ok: bool = True) -> None:
    Audit(root / "local" / "audit.jsonl").record(tool, ok, "modes", mode_id, "ui")


def _summary(mode: modes.Mode) -> dict[str, Any]:
    allowed = modes.allowed_tools(mode)
    return {
        "id": mode.id,
        "title": mode.title,
        "description": mode.description,
        "source": mode.source,
        "tier": mode.tier,
        "changed": mode.changed,
        "based_on": mode.based_on,
        "limits": None if allowed is None else len(allowed),
    }


def api_modes(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    root = state.workspace().root
    found, problems = modes.load_all(root)
    return {
        "modes": [_summary(m) for m in found],
        "drafts": [
            {
                "id": d.id,
                "title": d.title,
                "description": d.description,
                "proposed_by": d.proposed_by,
                "replaces": (root / "modes" / f"{d.id}.md").is_file(),
            }
            for d in modes.list_drafts(root)
        ],
        "problems": [{"id": p.id, "message": p.message} for p in problems],
        "declined": (modes.modes_dir(root) / modes.NONE_MARKER).is_file(),
    }


def api_mode(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    root = state.workspace().root
    mode_id = _id(query)
    if (modes.drafts_dir(root) / f"{mode_id}.md").is_file() and query.get("draft"):
        draft = next(d for d in modes.list_drafts(root) if d.id == mode_id)
        return {
            **_summary(draft),
            "text": modes.to_text(draft),
            "editable": True,
            "draft": True,
            "current": _current_text(root, mode_id),
        }
    mode = modes.get(root, mode_id)
    return {
        **_summary(mode),
        "text": modes.to_text(mode),
        "editable": mode.source != "builtin",
        "draft": False,
        "diff": modes.diff(root, mode_id) if mode.source == "forked" else "",
        "allowed_tools": modes.allowed_tools(mode),
    }


def _current_text(root: Path, mode_id: str) -> str | None:
    path = modes.modes_dir(root) / f"{mode_id}.md"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def api_mode_save(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    mode_id, text = _id(body), body.get("text")
    if not isinstance(text, str):
        raise ValidationError("the mode text is needed")
    modes.save(root, mode_id, text)
    _audit(root, "save_mode", mode_id)
    return {"ok": True}


def api_mode_new(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    modes.new(root, _id(body))
    _audit(root, "new_mode", _id(body))
    return {"ok": True}


def api_mode_fork(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    modes.fork(root, _id(body))
    _audit(root, "fork_mode", _id(body))
    return {"ok": True}


def api_mode_adopt(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Replace a fork with the current built-in; the old file is kept in `.history/`."""
    root = state.workspace().root
    modes.adopt(root, _id(body))
    _audit(root, "adopt_mode", _id(body))
    return {"ok": True}


def api_mode_keep(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Keep a fork as it is and stop reporting the built-in's change."""
    root = state.workspace().root
    modes.acknowledge(root, _id(body))
    _audit(root, "keep_mode", _id(body))
    return {"ok": True}


def api_mode_approve(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    text = body.get("text")
    modes.approve(root, _id(body), text if isinstance(text, str) else None)
    _audit(root, "approve_mode", _id(body))
    return {"ok": True}


def api_mode_reject(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    root = state.workspace().root
    modes.reject(root, _id(body))
    _audit(root, "reject_mode", _id(body))
    return {"ok": True}


def api_modes_sync(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Preview (default) or write the generated commands and AGENTS.md section."""
    ws = state.workspace()
    write = bool(body.get("write"))
    project = project_dir(ws)
    results = modes.apply_outputs(project, ws.root, create=True, dry_run=not write)
    if write:
        _audit(ws.root, "sync_modes", "all")
    return {
        "written": write,
        "results": [
            {"path": r.output.path.relative_to(project).as_posix(), "action": r.action}
            for r in results
        ],
    }


GET = {"/api/modes": api_modes, "/api/modes/one": api_mode}
POST = {
    "/api/modes/save": api_mode_save,
    "/api/modes/new": api_mode_new,
    "/api/modes/fork": api_mode_fork,
    "/api/modes/adopt": api_mode_adopt,
    "/api/modes/keep": api_mode_keep,
    "/api/modes/approve": api_mode_approve,
    "/api/modes/reject": api_mode_reject,
    "/api/modes/sync": api_modes_sync,
}
