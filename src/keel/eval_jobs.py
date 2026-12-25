"""A finished crew job as an eval: the same words, from the same starting commit, checked by the tests the job itself
added. The agents work in copies and never see those tests. Kept in the workspace's `local/`, since a task names a
folder of this machine; the results go where every eval's do."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

from keel import crew, evals, team
from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.jobtext import goal
from keel.projects import item_folder
from keel.store import Workspace

TEST = re.compile(
    r"(?:^|/)(?:tests?|__tests__|\w+Test)/|(?:^|/)test_[^/]+$|(?:_test|\.test|\.spec|Tests?)\.\w+$"
)
MOST_TIMES = 5
_run: dict[str, subprocess.Popen[bytes]] = {}  # the eval this page started


def _folder(ws: Workspace, task: str) -> Path:
    return ws.root / "local" / "evals" / task


def _commits(ws: Workspace, task: str) -> tuple[Path, str, str] | None:
    """(project folder, commit before the job, its last commit) of a job that committed something."""
    entry = crew.load_state(ws.root).get(task, {})
    base, last = str(entry.get("base", "")), str(entry.get("last_commit", ""))
    if entry.get("status") != "done" or not base or not last or base == last:
        return None
    return item_folder(ws, ws.get_item(crew.TODOS, task)), base, last


def jobs(ws: Workspace) -> list[dict[str, str]]:
    """Finished jobs that changed something, newest first: what can be done again in another way."""
    items = [i for i in ws.list_items(crew.TODOS, skip_invalid=True) if crew.TAG in i.tags]
    items.sort(key=lambda i: str(i.state_since), reverse=True)
    return [
        {"id": i.id, "title": i.title, "project": str(i.fields.get("project") or "")}
        for i in items
        if _commits(ws, i.id)
    ][:20]


def make(ws: Workspace, task: str, budget: float = 2.0) -> Path:
    """The task folder of a finished job. Files of its tests, as the job left them, become the hidden check."""
    item = ws.get_item(crew.TODOS, task)
    found = _commits(ws, task)
    if not found:
        raise ConflictError("only a finished job that committed something can be done again")
    project, base, last = found
    cfg = crew.load_config(ws.root)
    name = str(item.fields.get("project") or "")
    wanted, held = crew.project_check(ws.root, cfg, name, project)
    if held:
        raise ConflictError(f"allow this project's check first, on the Crew page: {wanted}")
    check = team.check_command(project, wanted)
    if not check:
        raise ConflictError("this project has no check, so nothing could say which way worked")
    try:
        asked = (crew.documents_path(ws.root, task) / "request.md").read_text(encoding="utf-8")
    except OSError:
        asked = str(item.fields.get("description") or item.title)
    asked = asked.strip()
    if not asked or asked.startswith(("-", "@backlog:")):
        asked = f"{goal(asked) or item.title}\n\n{item.fields.get('description') or ''}".strip()
    folder = _folder(ws, task)
    shutil.rmtree(folder, ignore_errors=True)
    tests = []
    names = evals._git(project, "diff", "--name-only", "--diff-filter=AMR", f"{base}..{last}")
    for path in names.splitlines():
        if not TEST.search(path) or ".." in Path(path).parts:
            continue
        target = folder / "hidden" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(evals._git(project, "show", f"{last}:{path}") + "\n", encoding="utf-8")
        tests.append(path)
    if check[:3] == ["uv", "run", "pytest"] and (own := [t for t in tests if t.endswith(".py")]):
        check = ["uv", "run", "pytest", "-q", *(t for t in own if "conftest" not in t)]
    folder.mkdir(parents=True, exist_ok=True)
    document = {
        "title": item.title,
        "request": f"{asked}\n\nCommit the work.",
        "repo": str(project.resolve()),
        "at": base,
        "check": shlex.join(check),
        **({"hidden": "hidden"} if tests else {}),
        "budget_usd": budget,
    }
    (folder / "task.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    evals.load_task(folder)
    return folder


def start(ws: Workspace, task: str, ways: list[str], times: int, budget: float) -> None:
    """Run it on its own, after the owner saw the most it can cost and said yes."""
    if working(ws)["on"]:
        raise ConflictError("one is running already")
    if type(times) is not int or not 1 <= times <= MOST_TIMES:
        raise ValidationError(f"between 1 and {MOST_TIMES} times")
    if not 0 < budget <= 20:
        raise ValidationError("a run may cost between $0 and $20")
    if len(evals.parse_ways(",".join(ways))) < 2:
        raise ValidationError("choose at least two ways to compare")
    folder = make(ws, task, budget)
    log = ws.root / "local" / "eval-run.log"
    log.unlink(missing_ok=True)
    with_ways = ["--ways", ",".join(ways), "--times", str(times), "--yes"]
    out = ws.root / evals.RESULTS
    _run["now"] = crew.detach(
        ws.root, "eval", "run", str(folder), *with_ways, "--out", str(out), log=log
    )


def working(ws: Workspace) -> dict[str, Any]:
    """Whether one runs, and the last lines of what it said."""
    now = _run.get("now")
    try:
        said = (ws.root / "local" / "eval-run.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        said = ""
    lines = [line.rstrip() for line in said.splitlines() if line.strip()]
    return {"on": bool(now and now.poll() is None), "said": lines[-3:]}


def stop() -> None:
    now = _run.get("now")
    if now is None or now.poll() is not None:
        raise NotFoundError("nothing is running")
    os.killpg(now.pid, 15)  # it has a session of its own, with its agents
