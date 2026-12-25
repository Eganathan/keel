"""The Numbers page's API: counts, and what a look suggested. Starting a look, putting a suggestion in the backlog and
opening a report are the owner's clicks."""

from __future__ import annotations

import contextlib
from typing import Any

from keel import crew, eval_jobs, evals, improve
from keel.errors import ConflictError, ValidationError
from keel.tools import Audit

Query = dict[str, list[str]]


def _evals(ws: Any) -> list[dict[str, Any]]:
    with contextlib.suppress(OSError, ValueError):
        return evals.summary(ws.root)
    return []


def api_numbers(state: Any, q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    days = (q.get("days") or [""])[0]
    return {
        **improve.numbers(ws, int(days) if days in {"7", "30", "90"} else improve.DAYS),
        "looks": improve.looks(ws)[:5],
        "working": improve.working(ws),
        "evals": _evals(ws),
        "again": eval_jobs.jobs(ws),
        "running": eval_jobs.working(ws),
        "most": improve.BUDGET,
    }


def api_working(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    return {**improve.working(ws), "eval": eval_jobs.working(ws)}


def api_act(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws, act = state.workspace(), body.get("act")
    result: dict[str, Any] = {"ok": True}
    if act == "look":
        if improve.working(ws)["on"]:
            raise ConflictError("a look is already under way")
        crew.detach(ws.root, "improve", "look")
    elif act == "eval":
        ways, times, budget = body.get("ways"), body.get("times"), body.get("budget")
        if not isinstance(ways, list) or not all(isinstance(w, str) for w in ways):
            raise ValidationError("choose the ways to compare")
        if not isinstance(budget, int | float) or isinstance(budget, bool):
            raise ValidationError("how much may a run cost?")
        eval_jobs.start(ws, str(body.get("job") or ""), ways, times, float(budget))
    elif act == "eval-stop":
        eval_jobs.stop()
    elif act == "question":
        result["text"] = improve.asked(ws)
    elif act == "take":
        improve.take(ws, str(body.get("answer") or ""))
    else:
        name, index = str(body.get("look") or ""), body.get("index")
        if type(index) is not int:
            raise ValidationError("which suggestion?")
        if act == "backlog":
            result["id"] = improve.to_backlog(ws, name, index)
        elif act == "dismiss":
            improve.dismiss(ws, name, index)
        elif act == "report":
            title, text = str(body.get("title") or ""), str(body.get("body") or "")
            result |= improve.report(ws, name, index, title, text)
        else:
            raise ValidationError("that is not something to do here")
    Audit(ws.root / "local" / "audit.jsonl").record(f"improve_{act}", True, None, None, "ui")
    return result


GET = {"/api/improve": api_numbers, "/api/improve/working": api_working}
POST = {"/api/improve/act": api_act}
