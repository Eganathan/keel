"""The Crew page's API. Giving a job, answering, approving and stopping are a person's acts, made in their own
browser, and each is written to the audit log. No agent starts except by one of them."""

from __future__ import annotations

import base64
import contextlib
import datetime
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from keel import (
    backlog,
    catalogue,
    crew,
    crew_cli,
    crew_log,
    goals,
    guard,
    guard_cli,
    jobtext,
    notify,
    permits,
    platforms,
    roles,
    ship,
    skills,
    team,
    to_verify,
)
from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.gitinfo import is_repository, run_git, warm
from keel.minimd import to_html
from keel.model import Item
from keel.projectkey import user_dir
from keel.projects import check_project, project_dir, project_paths
from keel.store import Workspace
from keel.tools import Audit

Query = dict[str, list[str]]
NEEDS_YOU = {
    "broke": 0,
    "approval": 0,
    "waiting": 0,
    "running": 1,
    "limited": 2,
    "queued": 2,
    "held": 3,
    "done": 4,
    "closed": 6,
}
EARLIER = 10  # finished jobs still listed, newest first


def _text(body: Any, key: str) -> str:
    value = body.get(key) if isinstance(body, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{key} is needed")
    return value.strip()


def _audit(ws: Workspace, what: str, task: str) -> None:
    Audit(ws.root / "local" / "audit.jsonl").record(what, True, crew.TODOS, task, "ui")


def _guarded(folder: Path) -> bool:
    where = run_git(folder, "rev-parse", "--git-path", "hooks")  # remembered: the page asks often
    hooks = folder / (where or ".git/hooks")
    return all(
        (hooks / name).is_file() and guard.MARK in (hooks / name).read_text(errors="replace")
        for name in guard.HOOKS
    )


def _projects(ws: Workspace) -> list[dict[str, Any]]:
    """Projects that are git repositories, and whether an agent may work in them."""
    base = project_dir(ws)
    folders = {pid: base / path for pid, path in sorted(project_paths(ws).items())}
    folders = {pid: folder for pid, folder in folders.items() if is_repository(folder)}
    warm((folder, ("rev-parse", "--git-path", "hooks")) for folder in folders.values())
    found = []
    for pid, folder in folders.items():
        ready = _guarded(folder)
        why = "" if ready else "the guard is not installed there"
        found.append({"id": pid, "ready": ready, "why": why})
    return found


@lru_cache(maxsize=256)
def _timed(path: Path, _changed: int) -> tuple[str, int, tuple[str, ...]]:
    """When a job began, the seconds its turns took and who took them, from its log; read again only when the
    log changes."""
    began, open_at, seconds = "", None, 0.0
    team: dict[str, None] = {}  # in the order each first worked
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            at = datetime.datetime.fromisoformat(row["at"])
        except (ValueError, KeyError, TypeError):  # a line being written right now
            continue
        began = began or row["at"]
        turn = re.fullmatch(r"(.+?) started(?: on \S+)?", str(row.get("text", "")))
        if row.get("who") == "keel" and turn:
            team[turn[1]] = None
            open_at = at
        elif row.get("who") in {"keel", "you"}:
            if open_at and row["who"] == "keel":
                seconds += (at - open_at).total_seconds()
            open_at = None
    return began, round(seconds), tuple(team)


def _timing(root: Path, task: str) -> tuple[str, int, tuple[str, ...]]:
    path = crew_log.path(root, task)
    try:
        return _timed(path, path.stat().st_mtime_ns)
    except OSError:
        return "", 0, ()


def _ahead(ws: Workspace, state: dict[str, dict[str, Any]], task: str, project: str) -> str:
    """The title of the job at work in `project`: what a waiting job there is waiting for."""
    for other, entry in state.items():
        if other != task and crew.is_working(ws.root, entry, project):
            with contextlib.suppress(KeelError):
                item = ws.get_item(crew.TODOS, other)
                if str(item.fields.get("project") or "") == project:
                    return item.title
    return ""


def _row(
    ws: Workspace, item: Item, state: dict[str, dict[str, Any]], held: dict[str, str]
) -> dict[str, Any]:
    entry = state.get(item.id, {})
    flow = str(entry.get("flow", ""))
    names = crew.stages(entry)
    steps = [roles.ROLES[n].title if n in roles.ROLES else "Agent" for n in names]
    step = min(int(entry.get("step", 0)), len(steps) - 1)
    project = str(item.fields.get("project") or "")
    status = str(entry.get("status", ""))
    broke = "" if item.state in crew.CLOSED else crew.broke(ws, entry, project)
    why = ""
    if item.state in crew.CLOSED:
        status = "closed"
    if status == "running" and not crew.is_working(ws.root, entry, project):
        status = "retry"  # its runner is gone: the next one picks it up
    if status == "done" and item.state not in crew.FINISHED:
        status = ""  # sent back
    if (
        status in crew.RUNNABLE
    ):  # not `elif`: a job sent back is queued, and must not drop off the list
        status = "queued"
        reason = held.get(item.id, "")
        if reason not in {"", "next", "running", "after"}:
            status, why = "held", reason
    if broke and status == "queued":
        status = "broke"  # nobody will carry it on unless the owner says
    at, seconds, team = _timing(ws.root, item.id)
    said = crew_log.read(ws.root, item.id)[-1:] if status == "running" else []
    return {
        "id": item.id,
        "at": at or str(item.state_since or ""),
        "seconds": seconds,
        "team": list(team),
        "title": item.title,
        "project": project,
        "flow": flow,
        "steps": steps,
        "step": step,
        "role": steps[step],
        "status": status,
        "why": why,
        "broke": broke,
        "question": str(entry.get("question", "")),
        "cost": float(entry.get("total_cost", 0)),
        "kind": str(entry.get("kind", "")),
        # at a brief, the owner may give the job to a different team
        "asks_team": status == "approval" and flow == "auto",
        "rating": next((r["rating"] for r in reversed(crew.ratings(ws.root, item.id))), 0),
        "pause": [p for p in entry.get("pause", []) if p in roles.ROLES],
        "held_back": status == "approval" and bool(entry.get("held_back")),
        "permit": _permit(entry) if status in {"approval", "waiting"} else None,
        "since": float(entry.get("since", 0)) if status == "running" else 0,
        "latest": {"text": said[0]["text"][:200], "at": said[0]["at"]} if said else None,
        "behind": (crew.waits(ws, entry)[0] or _ahead(ws, state, item.id, project))
        if status == "queued"
        else "",
        "goal": str(entry.get("goal", "")),
        "checking": str(entry.get("checking", "")) if status == "running" else "",
        "checking_since": float(entry.get("checking_since", 0)) if status == "running" else 0,
        "later": [{"id": n, "title": roles.ROLES[n].title} for n in names[step + 1 :]],
        "state": item.state,
    }


def _permit(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The commands a job asks to run: each as it is shown, and the one that was refused."""
    if not (asked := entry.get("permit")):
        return None
    return {"commands": [permits.plain(r) for r in asked["rules"]], "said": asked.get("said", "")}


def _rows(ws: Workspace) -> list[dict[str, Any]]:
    state = crew.load_state(ws.root)
    _, held = crew.pick(ws, len(project_paths(ws)) or 1)
    items = [i for i in ws.list_items(crew.TODOS, skip_invalid=True) if crew.TAG in i.tags]
    closed = [i for i in items if i.state in crew.CLOSED]
    closed.sort(key=lambda i: str(i.state_since), reverse=True)
    rows = [
        _row(ws, i, state, held) for i in [i for i in items if i not in closed] + closed[:EARLIER]
    ]
    rows.sort(key=lambda r: (r["at"], r["id"]), reverse=True)  # newest first within each group
    return sorted(rows, key=lambda r: NEEDS_YOU.get(r["status"], 5))


def _backlog(ws: Workspace) -> list[dict[str, str]]:
    """The open items `@backlog:` suggests."""
    return [
        {
            "name": item.id,
            "title": item.title,
            "project": str(item.fields.get("project") or ""),
            "kind": "backlog",
        }
        for item in ws.list_items(crew.TODOS, skip_invalid=True)
        if crew.TAG not in item.tags and item.state not in crew.FINISHED
    ]


def api_crew(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    return {
        "tasks": _rows(ws),
        "goals": [goals.short(ws, doc) for doc in goals.every(ws)],
        "backlog": _backlog(ws),
        "projects": _projects(ws),
        "skills": _offered(ws.root),
        "budget": crew.load_config(ws.root).budget_usd,
        "telegram": notify.load_config(user_dir()) is not None,
    }


def _task(ws: Workspace, task: str) -> Item:
    crew_log.path(ws.root, task)  # refuses anything that is not an id
    item = ws.get_item(crew.TODOS, task)
    if crew.TAG not in item.tags:
        raise ConflictError(f"{task} is not one of the crew's tasks")
    return item


def _result(folder: Path, base: str, where: str) -> dict[str, Any]:
    """What a job left behind: the commits since it started, and which of them are still only on this machine."""
    log = run_git(folder, "log", "--format=%H%x09%h%x09%s", f"{base}..HEAD") or ""
    ahead = run_git(folder, "rev-list", "@{upstream}..HEAD") if log else ""
    commits = []
    for line in log.splitlines():
        full, short, subject = line.split("\t", 2)
        pushed = None if ahead is None else full not in ahead.split()  # None: nowhere to push to
        commits.append({"hash": short, "subject": subject, "pushed": pushed})
    return {"folder": where, "commits": commits}


def api_accept(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """The owner has checked finished work: the todo is done, and the job leaves the list of things to check."""
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    if item.state != "testing":
        raise ConflictError(f"{item.id} is not waiting to be checked")
    ws.move_through(crew.TODOS, item.id, "done")
    _audit(ws, "crew_accept", item.id)
    return {"ok": True}


def _upcoming(ws: Workspace, entry: dict[str, Any], status: str) -> list[str]:
    """The roles still to take a turn; what already happened is in the conversation."""
    if status in {"done", "closed"}:
        return []
    designer = crew.load_config(ws.root).designer
    later = crew.stages(entry)[int(entry.get("step", 0)) + 1 :]
    return [
        roles.ROLES[n].title for n in later if n in roles.ROLES and (designer or n != "designer")
    ]


def api_counts(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    """How much is going on, cheaply: the sidebar asks on every page."""
    ws = state.workspace()
    entries = crew.load_state(ws.root)
    found = {"working": 0, "needs": 0, "check": 0}
    for item in ws.list_items(crew.TODOS, skip_invalid=True):
        if crew.TAG not in item.tags or item.state in crew.CLOSED:
            continue
        entry = entries.get(item.id, {})
        status = str(entry.get("status", ""))
        project = str(item.fields.get("project") or "")
        if crew.is_working(ws.root, entry, project):
            found["working"] += 1
        elif status in {"approval", "waiting"} or crew.broke(ws, entry, project):
            found["needs"] += 1
        elif status == "done" and item.state in crew.FINISHED:
            found["check"] += 1
    for doc in goals.every(ws):
        if doc["status"] in {"plan", "short"} or doc.get("error"):
            found["needs"] += 1
    return found


def _folder(ws: Workspace, item: Item) -> tuple[str, Path]:
    project = str(item.fields.get("project") or "")
    check_project(ws, project)
    return project, project_dir(ws) / project_paths(ws)[project]


def _to_allow(ws: Workspace, project: str) -> str:
    """The workspace's own check for this project, while the owner has not allowed it on this machine."""
    wanted = crew.load_config(ws.root).checks.get(project, "")
    return "" if not wanted or crew.allowed(ws.root, "checks", project, wanted) else wanted


def api_ship_plan(state: Any, q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    project, folder = _folder(ws, _task(ws, (q.get("id") or [""])[0]))
    return {"project": project, **ship.plan(folder), "allow": _to_allow(ws, project)}


def api_ship(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """The owner's click: push, then take the job off the list of things to check."""
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    status = crew.load_state(ws.root).get(item.id, {}).get("status")
    if item.state == "dropped" or (status != "done" and item.state not in crew.CLOSED):
        raise ConflictError("only finished work that you kept is shipped")
    project, folder = _folder(ws, item)
    if wanted := _to_allow(ws, project):
        if not isinstance(body, dict) or body.get("allow") != wanted:
            raise ConflictError(
                f"crew/config.json asks Ship to run `{wanted}`, which you have not allowed on this machine"
            )
        crew.allow(ws.root, "checks", project, wanted)
    # one Keel suggested runs only if the owner allowed it; one from the workspace was allowed just above
    known, held = crew.project_check(ws.root, crew.load_config(ws.root), project, folder)
    check = team.check_command(folder, "" if held else known)
    head = str(body.get("head", "")) if isinstance(body, dict) else ""
    with crew.project_lock(ws.root, project) as free:  # no agent starts while this pushes
        if not free:
            raise ConflictError(f"an agent is working in {project}; ship when it has finished")
        sent = ship.ship(folder, ws.root, check, head)
    if item.state == "testing":
        ws.move_through(crew.TODOS, item.id, "done")
    crew_log.add(ws.root, item.id, "you", f"Shipped {len(sent)} commit(s).")
    _audit(ws, "crew_ship", item.id)
    return {"commits": sent}


def api_rate(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    rating = body.get("rating")
    if type(rating) is not int or not 1 <= rating <= 5:
        raise ValidationError("a rating is a whole number from 1 to 5")
    feedback = str(body.get("feedback") or "").strip()[:2000]
    crew.rate(ws.root, item.id, str(item.fields.get("project") or ""), rating, feedback)
    _audit(ws, "crew_rate", item.id)
    return {"rating": rating}


def api_preview(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    project, folder = _folder(ws, item)
    if isinstance(body, dict) and body.get("stop"):
        return {"stopped": ship.stop_preview(project), "url": ""}
    steps = crew.documents(ws.root, item.id).get(to_verify.NAME, "")
    if isinstance(body, dict) and "keep" in body:  # the owner's yes to a command an agent wrote
        command = to_verify.run_command(steps)
        if body["keep"] != command or "{port}" not in command:
            raise ValidationError("that is not the command this job's steps name now: look again")
        previews = crew.load_config(ws.root).previews
        crew.save_setting(ws.root, "previews", {**previews, project: {"command": command}})
        crew.allow(ws.root, "previews", project, {"command": command})  # they have just read it
        _audit(ws, "crew_keep_command", item.id)
        return {"url": ""}
    configured = crew.load_config(ws.root).previews.get(project, {})
    command = configured.get("command", "")
    if command and not crew.allowed(ws.root, "previews", project, configured):
        if not isinstance(body, dict) or body.get("allow") != command:
            return {"url": "", "allow": command}
        crew.allow(ws.root, "previews", project, configured)
    url = ship.start_preview(project, folder, configured)
    _audit(ws, "crew_preview", item.id)
    return {"url": to_verify.joined(url, steps)}


def _to_verify(ws: Workspace, project: str, text: str) -> dict[str, Any]:
    """How to check the job, whether Keel can serve it, and a command it could keep for that."""
    drawn = to_html(to_verify.readable(text)) if text else ""
    try:
        folder = project_dir(ws) / project_paths(ws)[project]
    except (KeyError, KeelError):
        return {"verify": drawn, "can_try": False, "keep": ""}
    can = to_verify.can_serve(folder, crew.load_config(ws.root).previews.get(project, {}))
    command = to_verify.run_command(text)
    keep = command if not can and "{port}" in command else ""
    return {"verify": drawn, "can_try": can, "keep": keep}


def _records(past: str) -> list[dict[str, Any]]:
    """Each turn's checks, in order, from the job's history, which only Keel writes."""
    titles = {card.title for card in roles.ROLES.values()} | {"Agent"}
    found: list[dict[str, Any]] = []
    apart = True  # Keel's lines are the last run of ticks; an earlier one was the reply's own
    for line in past.splitlines():
        head = re.fullmatch(r"## (.+?)(?: \(\S+\))?", line)
        if head and head[1] in titles:
            found.append({"who": head[1], "checks": []})
            apart = True
        elif found and line.startswith(("- ✓ ", "- ✗ ", "- no check ")):
            ok = {"✓": True, "✗": False}.get(line[2])
            said = line[2 if ok is None else 4 :].replace("`", "")
            if apart:
                found[-1]["checks"], apart = [], False
            found[-1]["checks"].append({"ok": ok, "text": said})
        else:
            apart = True
    return found


def api_task(state: Any, query: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, (query.get("id") or [""])[0])
    since = (query.get("since") or ["0"])[0]
    start = int(since) if since.isdigit() else 0
    # this job only: the page asks every second or so while an agent works
    state_now = crew.load_state(ws.root)
    project = str(item.fields.get("project") or "")
    held: dict[str, str] = {}
    if str(state_now.get(item.id, {}).get("status", "")) in crew.RUNNABLE:
        held = crew.pick(ws, 1, project)[1]
    row = _row(ws, item, state_now, held)
    log = crew_log.read(ws.root, item.id, start)
    base = str(state_now.get(item.id, {}).get("base", ""))
    changed = ""
    # not while it works: the files are still moving, and each look would be another git run
    if base and row["status"] != "running" and project in project_paths(ws):
        folder = project_dir(ws) / project_paths(ws)[project]
        changed = run_git(folder, "diff", "--stat", f"{base}..HEAD") or ""
    result = None
    if base and row["status"] != "running" and project in project_paths(ws):
        result = _result(
            project_dir(ws) / project_paths(ws)[project], base, project_paths(ws)[project]
        )
    past = crew.history(ws.root, item.id)
    entry = state_now.get(item.id, {})
    outside: list[str] = []
    last = str(
        entry.get("last_commit", "")
    )  # the job's own commits end here: later ones are not its
    if (
        base
        and last
        and entry.get("allowed")
        and row["status"] != "running"
        and project in project_paths(ws)
    ):
        folder = project_dir(ws) / project_paths(ws)[project]
        # quotepath off, or a name with an accent comes back escaped and never matches `Files:`
        names = run_git(
            folder, "-c", "core.quotepath=off", "diff", "--name-only", f"{base}..{last}"
        )
        names = names or ""
        outside = jobtext.outside(names.splitlines(), entry["allowed"])
    for said in log:
        if said.get("who") not in {"you", "tool"}:  # agents write Markdown
            said["html"] = to_html(str(said.get("text", "")))
    documents = crew.documents(ws.root, item.id)
    how = documents.pop(to_verify.NAME, "")  # shown on its own, on top
    order = sorted(documents, key=lambda name: name != "handover.md")  # what you got, first
    url = ship.preview_url(project)
    writers = {card.document: card.title for card in roles.ROLES.values() if card.document}
    writers[crew.FOLLOW_UP_DOCUMENT] = writers.get("brief.md", "")
    return {
        "result": result,
        "outside": outside,
        # deleting such a job leaves the item, and the page says so
        "from_backlog": item.id in backlog.codes(crew.request(ws.root, item.id)),
        "turns": crew.turns(ws.root, item.id),
        "upcoming": _upcoming(ws, entry, row["status"]),
        "preview": to_verify.joined(url, how) if url else "",
        **_to_verify(ws, project, how),
        "rated": next(iter(reversed(crew.ratings(ws.root, item.id))), None),
        "question_html": to_html(row["question"]) if row["question"] else "",
        "shots": [  # `at` changes when a picture is taken again under the same name
            {"name": name, "at": (crew.evidence_path(ws.root, item.id) / name).stat().st_mtime_ns}
            for name in crew.screenshots(ws.root, item.id)
        ],
        "records": _records(past),
        "skills": _offered(ws.root),
        "changed": changed,
        "task": row,
        "log": log,
        "total": start + len(log),
        "documents": [
            {"name": name, "role": writers.get(name, ""), "html": to_html(documents[name])}
            for name in order
        ],
    }


def api_new(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    project, job = _text(body, "project"), _text(body, "prompt")
    flow = str(body.get("flow") or "")
    if flow not in crew.FLOWS:
        raise ValidationError("flow is auto, research, quick, full, ui or empty")
    check_project(ws, project)
    reopen = body.get("reopen") is True
    try:
        task = crew_cli.add_task(ws, project, job, flow, client="ui", reopen=reopen)
    except backlog.Finished as asked:
        return {"confirm": str(asked)}  # nothing was written; the page asks, then sends again
    _audit(ws, "crew_new", task)
    return {"id": task, **crew.start(ws, ws.get_item(crew.TODOS, task))}


def api_say(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    if not crew.answer(ws, item.id, _text(body, "text")):
        raise ConflictError("it is not waiting for you; if it is working, stop it first")
    _audit(ws, "crew_say", item.id)
    return crew.start(ws, ws.get_item(crew.TODOS, item.id))


def api_approve(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    kind = str(body.get("kind") or "")
    if not crew.approve(ws, item.id, kind):
        raise ConflictError("there is nothing to approve")
    _audit(ws, "crew_approve", item.id)
    return crew.start(ws, item)


def api_permit(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Allow the commands a job asked for (or every command in its project) and let it go on."""
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    everything = body.get("everything") is True
    asked = _permit(crew.load_state(ws.root).get(item.id, {}))
    if not everything and (not asked or body.get("commands") != asked["commands"]):
        raise ConflictError("what it asks for has changed since it was shown: look again")
    if not crew.permit(ws, item.id, everything):
        raise ConflictError("it asks for no permission")
    _audit(ws, "crew_permit", item.id)
    return crew.start(ws, ws.get_item(crew.TODOS, item.id))


def api_may(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Give a project (or `*`, all of them) every command, or take one back."""
    ws = state.workspace()
    project, rule = _text(body, "project"), _text(body, "rule")
    if project != permits.EVERY and project not in project_paths(ws):
        raise ValidationError(f"there is no project called {project}")
    if body.get("on") is True:
        if rule != permits.EVERY:
            raise ValidationError("one command is allowed where a job asks for it")
        permits.give(ws.root, project, [rule])
    else:
        permits.take(ws.root, project, rule)
    _audit(ws, "crew_may", project)
    return {"ok": True}


def api_run(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    _audit(ws, "crew_run", item.id)
    crew.restart(ws, item.id)
    return crew.start(ws, item)


def api_stop(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    task = _text(body, "id")
    if not crew.stop(ws, task):
        raise ConflictError(
            "nothing this page can stop (a runner started in a terminal stops there)"
        )
    _audit(ws, "crew_stop", task)
    return {"ok": True}


def api_discard(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    crew.discard(ws, item.id)
    _audit(ws, "crew_discard", item.id)
    return {"ok": True}


def api_remove(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    crew.delete(ws, item.id)
    _audit(ws, "crew_delete", item.id)
    return {"ok": True}


def api_pause(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, _text(body, "id"))
    before = body.get("before")
    if not isinstance(before, list) or not all(name in roles.ROLES for name in before):
        raise ValidationError("before is a list of roles")
    crew.remember(ws.root, item.id, pause=before)
    _audit(ws, "crew_pause", item.id)
    return {"ok": True}


def api_halt(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    project = _text(body, "project")
    check_project(ws, project)
    held = crew.halt(ws, project)
    _audit(ws, "crew_halt", project)
    return {"held": held}


def api_roles(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    cfg = crew.load_config(ws.root)
    found = []
    for name, built_in in roles.ROLES.items():
        own, moved = roles.replacement(ws.root, name)
        found.append(
            {
                "id": name,
                "title": built_in.title,
                "writes": built_in.writes,
                "model": cfg.models.get(name, ""),
                "off": name == "designer" and not cfg.designer,
                "default_model": cfg.model or team.MODELS[name],
                "card": built_in.brief,
                "added": roles.additions(ws.root, name),
                "replaced": own,
                "upstream_changed": moved,
                "skills": [
                    {"url": url, "name": skills.name_for(ws.root, url)}
                    for url in cfg.skills.get(name, [])
                ],
                "standard": sorted(n for n in _standing(name) if skills.saved(ws.root, n)),
            }
        )
    return {"roles": found, "models": [*team.LADDER, "fable"]}


def api_role(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Change what one role is told, or which model it runs on."""
    ws = state.workspace()
    name = _text(body, "id")
    if name not in roles.ROLES:
        raise ValidationError(f"there is no role called {name}")
    for key in ("added", "replaced", "model"):
        if key in body and not isinstance(body[key], str):
            raise ValidationError(f"{key} is text")
    if "model" in body and body["model"] not in {"", *team.LADDER, "fable"}:
        raise ValidationError("the model is haiku, sonnet, opus, fable or empty")
    if "off" in body:
        if name != "designer" or not isinstance(body["off"], bool):
            raise ValidationError("only the designer can be turned off, with true or false")
        crew.save_setting(ws.root, "designer", not body["off"])
    if "added" in body:
        roles.save_additions(ws.root, name, body["added"])
    if "replaced" in body:
        roles.save_replacement(ws.root, name, body["replaced"])
    if "model" in body:
        models = {k: v for k, v in crew.load_config(ws.root).models.items() if k != name}
        if body["model"]:
            models[name] = body["model"]
        crew.save_setting(ws.root, "models", models)
    _audit(ws, "crew_role", name)
    return {"ok": True}


def api_shot(state: Any, q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    item = _task(ws, (q.get("id") or [""])[0])
    name = (q.get("name") or [""])[0]
    if name not in crew.screenshots(ws.root, item.id):
        raise NotFoundError("there is no such screenshot")
    data = (crew.evidence_path(ws.root, item.id) / name).read_bytes()
    return {"src": f"data:image/png;base64,{base64.b64encode(data).decode()}"}


def _platforms(ws: Workspace) -> list[dict[str, Any]]:
    cfg = crew.load_config(ws.root)
    found = []
    for project, where in sorted(project_paths(ws).items()):
        folder = project_dir(ws) / where
        if not folder.is_dir():
            continue
        chosen = cfg.platforms.get(project, "")
        kind = platforms.of(folder, chosen)
        wanted, held = crew.project_check(ws.root, cfg, project, folder)
        spec = platforms.PLATFORMS[kind].spec if kind else ""
        found.append(
            {
                "project": project,
                "chosen": chosen,
                "found": platforms.detect(folder),
                "spec": spec,
                "spec_saved": bool(spec) and bool(skills.saved(ws.root, spec)),
                "check": wanted or " ".join(team.check_command(folder, "")),
                "own_check": cfg.checks.get(project, ""),
                "held": held,
                "may": platforms.tools_for(wanted) if wanted else [],
                "given": [
                    {"rule": r, "text": permits.plain(r)} for r in permits.given(ws.root, project)
                ],
            }
        )
    return found


def api_platforms(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    rows = _platforms(ws)
    needed = platforms.standard(r["chosen"] or r["found"] for r in rows)
    return {
        "projects": rows,
        "platforms": [{"id": p.id, "title": p.title} for p in platforms.PLATFORMS.values()],
        "missing": [n for n in needed if not skills.saved(ws.root, n)],
        "source": platforms.SITE,
        "everywhere": permits.EVERY in permits.given(ws.root, permits.EVERY),
    }


def api_platform(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Choose a project's platform or check, or say yes to the check that was shown."""
    ws = state.workspace()
    project = _text(body, "project")
    if project not in project_paths(ws):
        raise ValidationError(f"there is no project called {project}")
    cfg = crew.load_config(ws.root)
    if "platform" in body:
        kind = body["platform"]
        if kind != "" and kind not in platforms.PLATFORMS:
            raise ValidationError("that is not a platform Keel knows")
        rest = {p: k for p, k in cfg.platforms.items() if p != project}
        crew.save_setting(ws.root, "platforms", {**rest, project: kind} if kind else rest)
    if "check" in body:
        check = body["check"]
        if not isinstance(check, str) or "\n" in check or len(check) > 300:
            raise ValidationError("a check is one command")
        checks = {p: c for p, c in cfg.checks.items() if p != project}
        check = check.strip()
        crew.save_setting(ws.root, "checks", {**checks, project: check} if check else checks)
        if check:
            crew.allow(ws.root, "checks", project, check)  # the owner has just typed it here
    if "allow" in body:
        folder = project_dir(ws) / project_paths(ws)[project]
        wanted, _ = crew.project_check(ws.root, crew.load_config(ws.root), project, folder)
        if not wanted or body["allow"] != wanted:
            raise ConflictError("the command has changed since it was shown: look again")
        crew.allow(ws.root, "checks", project, wanted)
    _audit(ws, "crew_platform", project)
    return {"ok": True}


def api_standard(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    """Save the first copy of the standard skills and specs these projects need."""
    ws = state.workspace()
    got, failed = platforms.fetch_standard(
        ws.root, [r["chosen"] or r["found"] for r in _platforms(ws)]
    )
    _audit(ws, "crew_standard", str(len(got)))
    return {"saved": got, "failed": failed}


def _used_by(ws: Workspace, name: str) -> list[tuple[str, str]]:
    """The roles given this skill for every job, and the address each was given."""
    cfg = crew.load_config(ws.root)
    return [
        (roles.ROLES[role].title, url)
        for role, urls in cfg.skills.items()
        for url in urls
        if role in roles.ROLES and skills.name_for(ws.root, url) == name
    ]


def _offered(root: Path) -> list[dict[str, str]]:
    return [{"name": name, "kind": skills.kind_of(root, name)} for name in skills.library(root)]


def _about(text: str) -> str:
    """What a page says it is: its front matter's description, else its first plain sentence."""
    if text.startswith("---\n"):
        head, _, text = text[4:].partition("\n---")
        if said := re.search(r"^description:\s*(.+)$", head, re.M):
            return _brief(said[1].strip().strip("\"'"))
    lines = (line.strip() for line in text.splitlines())
    return _brief(next((line for line in lines if line and line[0] not in "#-|>`*<"), ""))


def _brief(text: str, most: int = 200) -> str:
    """As many whole sentences as fit, or whole words."""
    if len(text) <= most:
        return text
    end = text.rfind(". ", 0, most)
    return text[: end + 1] if end > 40 else text[:most].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def api_library(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    found = []
    for name in skills.library(ws.root):
        used = _used_by(ws, name)
        url = skills.source(ws.root, name) or (used[0][1] if used else "")
        found.append(
            {
                "name": name,
                "kind": skills.kind_of(ws.root, name),
                "url": url if "://" in url else "",  # one written here is given by its name
                "about": _about(skills.saved(ws.root, name)),
                "roles": [title for title, _url in used],
                "standard": [
                    card.title for card in roles.ROLES.values() if name in _standing(card.id)
                ],
            }
        )
    return {"skills": found}


def _standing(role: str) -> set[str]:
    """What the role is given without being asked: the general steps, and any platform's spec."""
    return {n for p in platforms.PLATFORMS for n in platforms.names_for(role, p)}


def api_page(state: Any, q: Query, _b: Any) -> dict[str, Any]:
    """One page of the library, or of a catalogue before it is kept, to read."""
    ws = state.workspace()
    url, name = (q.get("url") or [""])[0], (q.get("name") or [""])[0]
    if url:
        text = catalogue.look(crew.load_config(ws.root).catalogues, url)
    elif not (text := skills.saved(ws.root, name)):
        raise NotFoundError(f"there is nothing called {name}")
    used = {title for title, _url in _used_by(ws, name)} if name else set()
    # front matter is for programs: it is not drawn
    body = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S)
    if base := url or skills.source(ws.root, name):  # its links to its own site keep working here
        body = re.sub(r"\]\((/[^)\s]*)\)", lambda m: f"]({urljoin(base, m[1])})", body)
    return {
        "text": text,
        "html": to_html(body),
        "roles": [
            {"id": card.id, "title": card.title, "on": card.title in used}
            for card in roles.ROLES.values()
        ],
    }


def api_browse(state: Any, _q: Query, _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    addresses = crew.load_config(ws.root).catalogues
    return {**catalogue.browse(ws.root, addresses), "catalogues": addresses}


def api_catalogue(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Add or remove a list to browse. A list that cannot be read is not added."""
    ws = state.workspace()
    act, url = _text(body, "act"), _text(body, "url")
    have = [u for u in crew.load_config(ws.root).catalogues if u != url]
    if act == "add":
        if not catalogue.entries(url):
            raise ValidationError("no pages are listed there: give the address of an llms.txt")
        have.append(url)
    elif act != "remove":
        raise ValidationError("act is add or remove")
    crew.save_setting(ws.root, "catalogues", have)
    _audit(ws, f"crew_catalogue_{act}", url[:200])
    return {"ok": True}


def _give(ws: Workspace, name: str, wanted: Any) -> None:
    """Exactly these roles are given this page on every job."""
    if not isinstance(wanted, list) or any(r not in roles.ROLES for r in wanted):
        raise ValidationError("roles is a list of role ids")
    # one written here has no address; its name stands in for one
    url = skills.source(ws.root, name) or name
    every = crew.load_config(ws.root).skills
    kept: dict[str, list[str]] = {}
    for role in roles.ROLES:
        others = [u for u in every.get(role, []) if skills.name_for(ws.root, u) != name]
        if now := [*others, *([url] if role in wanted else [])]:
            kept[role] = now
    crew.save_setting(ws.root, "skills", kept)


def api_keep(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    """Keep, change, remove or bring up to date one of the owner's skills."""
    ws = state.workspace()
    act = _text(body, "act")
    name = skills.name_of(_text(body, "url")) if act == "add" else _text(body, "name")
    result: dict[str, Any] = {"ok": True, "name": name}
    kind = str(body.get("kind") or "")
    if kind and kind not in skills.KINDS:
        raise ValidationError(f"it is one of: {', '.join(skills.KINDS)}")
    if act in {"add", "save"} and name in project_paths(ws):
        raise ValidationError(f"{name} is a project's name; give the skill another")
    if act == "add":
        url = _text(body, "url")
        name = result["name"] = skills.name_for(ws.root, url)
        ours = skills.source(ws.root, name) == url or any(u == url for _t, u in _used_by(ws, name))
        if skills.saved(ws.root, name) and not ours:
            raise ConflictError(f"you already have something called {name}: rename it first")
        skills.keep(ws.root, url)
        if kind:
            skills.set_kind(ws.root, name, kind)
    elif act == "save":
        skills.write(ws.root, name, _text(body, "text"), kind)
    elif act == "edit":
        to, text = _text(body, "to"), _text(body, "text")
        if to != name:
            if to in project_paths(ws):
                raise ValidationError(f"{to} is a project's name; choose another")
            used = _used_by(ws, name)
            address = skills.source(ws.root, name) or (used[0][1] if used else "")
            givers = {title for title, _url in used}
            skills.rename(ws.root, name, to)
            if skills.name_of(address or name) == address:
                address = ""  # written here: the roles hold its name
            if address:
                skills.set_source(ws.root, to, address)  # the roles were given the address
            elif givers:
                _give(ws, to, [card.id for card in roles.ROLES.values() if card.title in givers])
            name = result["name"] = to
        if text.strip() != skills.saved(ws.root, name).strip():
            skills.write(ws.root, name, text)
        if kind:
            skills.set_kind(ws.root, name, kind)
    elif act == "remove":
        if used := _used_by(ws, name):
            who = ", ".join(sorted({title for title, _url in used}))
            raise ConflictError(f"{who} uses {name} on every job: untick it there first")
        skills.forget(ws.root, name)
    elif act == "check":
        url = skills.source(ws.root, name)
        result["diff"] = skills.check(ws.root, url) if url else ""
    elif act == "accept":
        if not skills.accept(ws.root, name):
            raise ConflictError("there is nothing waiting to be accepted")
    elif act == "give":
        if not skills.saved(ws.root, name):
            raise NotFoundError(f"there is nothing called {name}")
        _give(ws, name, body.get("roles"))
    else:
        raise ValidationError("act is add, save, edit, remove, check, accept or give")
    _audit(ws, f"crew_library_{act}", name)
    return result


def api_guard(state: Any, _q: Query, body: Any) -> dict[str, Any]:
    ws = state.workspace()
    project = _text(body, "project")
    check_project(ws, project)
    folder = project_dir(ws) / project_paths(ws)[project]
    lines = guard.install(folder, ws.root, guard_cli.keel_command())
    _audit(ws, "crew_guard", project)
    return {"lines": lines}


GET = {
    "/api/crew": api_crew,
    "/api/crew/task": api_task,
    "/api/crew/roles": api_roles,
    "/api/crew/skills": api_library,
    "/api/crew/platforms": api_platforms,
    "/api/crew/page": api_page,
    "/api/crew/browse": api_browse,
    "/api/crew/shot": api_shot,
    "/api/crew/counts": api_counts,
    "/api/crew/ship": api_ship_plan,
}
POST = {
    "/api/crew/new": api_new,
    "/api/crew/say": api_say,
    "/api/crew/approve": api_approve,
    "/api/crew/permit": api_permit,
    "/api/crew/may": api_may,
    "/api/crew/accept": api_accept,
    "/api/crew/ship": api_ship,
    "/api/crew/preview": api_preview,
    "/api/crew/rate": api_rate,
    "/api/crew/run": api_run,
    "/api/crew/stop": api_stop,
    "/api/crew/role": api_role,
    "/api/crew/platform": api_platform,
    "/api/crew/catalogue": api_catalogue,
    "/api/crew/standard": api_standard,
    "/api/crew/library": api_keep,
    "/api/crew/pause": api_pause,
    "/api/crew/halt": api_halt,
    "/api/crew/discard": api_discard,
    "/api/crew/delete": api_remove,
    "/api/crew/guard": api_guard,
}
