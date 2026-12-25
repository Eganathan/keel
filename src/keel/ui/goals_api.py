"""The page of one goal: its plan to approve, how its tasks stand, and whether it is reached."""

from __future__ import annotations

import contextlib
from statistics import median
from typing import Any

from keel import crew, goals, permits
from keel.errors import KeelError, ValidationError
from keel.store import Workspace
from keel.tools import Audit
from keel.ui import crew_api

Query = dict[str, list[str]]
FEW = 3  # finished jobs of a kind before their cost says anything


def _usual(ws: Workspace) -> dict[str, float]:
    """What a finished job of each kind has cost here, in the middle."""
    spent: dict[str, list[float]] = {}
    for entry in crew.load_state(ws.root).values():
        if entry.get("status") == "done" and (cost := float(entry.get("total_cost", 0))):
            spent.setdefault(str(entry.get("flow", "")), []).append(cost)
    return {flow: round(median(all_), 2) for flow, all_ in spent.items() if len(all_) >= FEW}


def api_goals(state: Any, q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    if not (goal := (q.get("id") or [""])[0]):
        return {"goals": [goals.short(ws, doc) for doc in goals.every(ws)]}
    doc = goals.view(ws, goals.load(ws, goal))
    now = crew.load_state(ws.root)
    _, held = crew.pick(ws, len(doc["tasks"]) or 1)
    for task in doc["tasks"]:
        with contextlib.suppress(KeelError):
            task["job"] = crew_api._row(ws, ws.get_item(crew.TODOS, task["id"]), now, held)
    for task in doc["plan"]:
        task["needs"] = [permits.plain(rule) for rule in goals.needs(ws, task)]
    budget = crew.load_config(ws.root).budget_usd
    return {**doc, "usual": _usual(ws), "budget": budget}


def api_act(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws, act = state.workspace(), body.get("act")
    goal, result = str(body.get("id") or ""), {"why": ""}
    if act == "new":
        goal = goals.new(ws, str(body.get("project") or ""), str(body.get("goal") or ""))
    elif act == "say":
        goals.say(ws, goal, str(body.get("text") or ""))
    elif act == "again":
        goals.again(ws, goal)
    elif act == "start":
        chosen = body.get("tasks")
        if not isinstance(chosen, list) or not all(isinstance(t, dict) for t in chosen):
            raise ValidationError("choose the tasks to start")
        result = goals.start(
            ws, goal, chosen, body.get("trusted") is True, body.get("allow") is True
        )
    elif act == "free":
        result = goals.free(ws, goal, str(body.get("task") or ""))
    elif act == "stop":
        goals.stop(ws, goal)
    elif act == "resume":
        result = goals.resume(ws, goal)
    elif act == "drop":
        goals.drop(ws, goal)
    else:
        raise ValidationError("that is not something a goal can do")
    Audit(ws.root / "local" / "audit.jsonl").record(f"goal_{act}", True, "goals", goal, "ui")
    return {"id": goal, **result}


GET = {"/api/goals": api_goals}
POST = {"/api/goals": api_act}
