"""`keel eval`: the same task done in two or more ways and checked by code, so that what a way of working costs can
be weighed against what it gets done.

A task is a folder with a `task.json`. A way is `plain` (one `claude -p` with the request, the tools a crew worker
has, and no Keel) or one of the crew's flows (`quick`, `full`, `auto`), each with a model if wanted
(`quick:haiku`). Every run gets a fresh temporary folder, its own Keel home and, for the crew, its own workspace;
the project is a copy or a clone with no remote, so the real one is never touched. Where the owner would be asked,
a fixed stand-in answers and is counted. One line per run goes to `evals/results.jsonl`: numbers, never text.

See docs/evals.md for what the numbers mean and what they do not prove."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import math
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel import __version__, crew, crew_cli, guard, team
from keel.errors import KeelError, ValidationError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox

RESULTS = "evals/results.jsonl"
FLOWS = ("plain", "quick", "full", "auto")
ANSWER = "Use your recommendation."  # what the stand-in owner says to a question
MAX_QUESTIONS = 2
MAX_ROUNDS = 25  # crew turns in one run, should money never run out
BUDGET = 2.0
FEW = 5  # below this many runs of a way, a difference is as likely chance as not
PROJECT = "app"
FIELDS = {"title", "request", "repo", "at", "check", "hidden", "budget_usd", "crew_check"}
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]*")
Say = Callable[[str], None]
# the owner's name, so no copy commits under a real address
IDENTITY = {"user.name": "Keel Eval", "user.email": "eval@example.com", "commit.gpgsign": "false"}


@dataclass(frozen=True)
class Task:
    name: str
    title: str
    request: str
    repo: Path
    is_git: bool
    at: str
    check: list[str]
    hidden: Path | None
    budget: float
    crew_check: str = ""  # the project's check in the crew's settings; "" is Keel's own guess


@dataclass(frozen=True)
class Way:
    name: str  # as written: quick:haiku
    flow: str
    model: str


def _inside(folder: Path, name: str, what: str) -> Path:
    found = (folder / name).resolve()
    if (
        not found.is_relative_to(folder.resolve())
        or found == folder.resolve()
        or not found.is_dir()
    ):
        raise ValidationError(f"task.json: {what} must be a folder inside the task folder")
    return found


def load_task(folder: Path) -> Task:
    """Read and check a task; nothing it names is run here."""
    try:
        raw = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValidationError(f"{folder}: task.json cannot be read ({error})") from error
    if not isinstance(raw, dict):
        raise ValidationError("task.json must hold an object")
    if unknown := sorted(set(raw) - FIELDS):
        raise ValidationError(f"task.json has fields Keel does not know: {', '.join(unknown)}")
    for name in ("title", "request", "repo", "check", "at", "hidden", "crew_check"):
        needed = name in {"title", "request", "repo", "check"}
        value = raw.get(name, "")
        if not isinstance(value, str) or (needed and not value.strip()):
            raise ValidationError(f"task.json: {name} must be text")
    request = raw["request"].strip()
    if request.startswith("-"):  # `claude -p` would read it as an option
        raise ValidationError("task.json: request must not start with -")
    budget = raw.get("budget_usd", BUDGET)
    if isinstance(budget, bool) or not isinstance(budget, int | float):
        raise ValidationError("task.json: budget_usd must be a number above 0")
    if not (math.isfinite(budget) and budget > 0):
        raise ValidationError("task.json: budget_usd must be a number above 0")
    named = raw["repo"]
    if named.startswith("~") or Path(named).is_absolute():
        repo = Path(named).expanduser().resolve()
        if not (repo / ".git").exists():
            raise ValidationError(f"task.json: repo {named} is not a git repository")
    else:
        repo = _inside(folder, named, "repo")
    is_git = (repo / ".git").exists()
    at = raw.get("at", "").strip()
    if at.startswith("-"):
        raise ValidationError("task.json: at must be a commit")
    if at and not is_git:
        raise ValidationError("task.json: at needs repo to be a git repository")
    try:
        check = shlex.split(raw["check"])
    except ValueError as error:
        raise ValidationError(f"task.json: check cannot be read ({error})") from error
    hidden = raw.get("hidden", "")
    return Task(
        name=folder.resolve().name,
        title=raw["title"].strip(),
        request=request,
        repo=repo,
        is_git=is_git,
        at=at,
        check=check,
        hidden=_inside(folder, hidden, "hidden") if hidden else None,
        budget=float(budget),
        crew_check=raw.get("crew_check", "").strip(),
    )


def parse_ways(text: str) -> list[Way]:
    ways: list[Way] = []
    for name in (part.strip() for part in text.split(",")):
        flow, colon, model = name.partition(":")
        if flow not in FLOWS or (colon and not MODEL.fullmatch(model)):
            raise ValidationError(
                f"'{name}' is not a way: use {', '.join(FLOWS)}, each with a model if wanted (quick:haiku)"
            )
        if any(way.name == name for way in ways):
            raise ValidationError(f"{name} is named twice; use --times to repeat it")
        ways.append(Way(name, flow, model))
    return ways


# -- the copy of the project ---------------------------------------------------------------------------------------


def _git(folder: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """Git with no hooks and no file watcher, whatever the repository or the machine say."""
    safe = ["-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false"]
    done = subprocess.run(
        ["git", *safe, "-C", str(folder), *args],
        capture_output=True,
        text=True,
        errors="replace",
        env=env,
        check=False,
    )
    if done.returncode != 0:
        raise KeelError(f"git {args[0]} failed: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def _commit_of(task: Task) -> str:
    return _git(task.repo, "rev-parse", "--verify", f"{task.at or 'HEAD'}^{{commit}}")


def _copy(task: Task, commit: str, dest: Path) -> str:
    """The project in a fresh folder, with no remote and nothing newer than its starting commit; that commit."""
    if task.is_git:
        options = ["--no-hardlinks", "--no-tags", "--no-checkout", "--template="]
        _git(dest.parent, "clone", "-q", *options, "--", str(task.repo), str(dest))
        try:
            branch = _git(dest, "symbolic-ref", "--short", "HEAD")
        except KeelError:
            branch = "main"
        _git(dest, "checkout", "-q", "-f", "-B", branch, commit)
        if _git(dest, "remote"):
            _git(dest, "remote", "remove", "origin")
        for ref in _git(dest, "for-each-ref", "--format=%(refname)").splitlines():
            if ref != f"refs/heads/{branch}":
                _git(dest, "update-ref", "-d", ref)
        # a task made from a finished feature must not leave the answer in the history
        _git(dest, "reflog", "expire", "--expire=now", "--all")
        _git(dest, "gc", "-q", "--prune=now")
    else:
        ignore = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")
        shutil.copytree(task.repo, dest, symlinks=True, ignore=ignore)
        _git(dest, "init", "-q", "-b", "main", "--template=")
    for name, value in IDENTITY.items():
        _git(dest, "config", name, value)
    if not task.is_git:
        _git(dest, "add", "-A")
        _git(dest, "commit", "-q", "--allow-empty", "-m", "start")
    return _git(dest, "rev-parse", "HEAD")


def _changes(project: Path, base: str, scratch: Path) -> tuple[int, int]:
    """(files, lines added and removed) since the start, committed or not. Counted in an index of its own, so the
    copy is left as the agent left it."""
    env = {**os.environ, "GIT_INDEX_FILE": str(scratch / "count.index")}
    _git(project, "read-tree", base, env=env)
    _git(project, "add", "-A", env=env)
    options = ["--cached", "--numstat", "--no-renames", "--no-ext-diff", "--no-textconv"]
    files = lines = 0
    for row in _git(project, "diff", *options, base, env=env).splitlines():
        added, removed, name = row.split("\t", 2)
        if "__pycache__" in name or name.endswith(".pyc"):
            continue
        files += 1
        lines += sum(int(n) for n in (added, removed) if n.isdigit())
    return files, lines


def _lay(hidden: Path, project: Path) -> None:
    """Copy the hidden files over the result, never through a link the agent may have left in their place."""
    for source in sorted(hidden.rglob("*")):
        if not source.is_file() or "__pycache__" in source.parts:
            continue
        *folders, name = source.relative_to(hidden).parts
        at = project
        for part in folders:
            at = at / part
            if at.is_symlink() or at.is_file():
                at.unlink()
            at.mkdir(exist_ok=True)
        target = at / name
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)
        shutil.copyfile(source, target)


def _check(task: Task, project: Path) -> str:
    """Lay the hidden files and run the check: empty when it passes."""
    if task.hidden:
        _lay(task.hidden, project)
    return team.run_check(project, task.check)


@contextlib.contextmanager
def _apart(home: Path) -> Iterator[None]:
    """A Keel of its own for this process and its agents: no linked Telegram, add-ons, memory or allowed commands."""
    before = dict(os.environ)
    for name in (
        "KEEL_WORKSPACE",
        "KEEL_ACTOR",
        "KEEL_TYPING_KEY",
        crew.DETACHED,
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
    ):
        os.environ.pop(name, None)
    os.environ["KEEL_HOME"] = str(home)
    # set and empty, so that no file fills them in
    os.environ.update(SMRITI="", SMRITI_KEY="", SMRITI_ENV=str(home / "no-smriti"))
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(before)


# -- the agent, metered --------------------------------------------------------------------------------------------


class Meter:
    """Stands between Keel and `claude -p` and notes what every call used. Numbers only."""

    def __init__(self, run: crew.Runner) -> None:
        self.run = run
        self.turns = self.tokens_new = self.tokens_out = 0
        self.cost = 0.0
        self.tokens_cached: int | None = None
        self.models: set[str] = set()
        self.billed: dict[str, float] = {}  # session -> what it has cost so far
        self.complete = True  # False when a call ended without saying what it cost
        self.timed_out = self.out_of_budget = self.limited = self.error = False
        self.why = ""  # said only on the screen, never recorded

    def __call__(
        self,
        line: list[str],
        folder: Path,
        seconds: int,
        on_line: Callable[[str], None] | None = None,
    ) -> str:
        self.turns += 1
        try:
            printed = self.run(line, folder, seconds, on_line=on_line)
        except subprocess.TimeoutExpired:
            self.complete, self.timed_out = False, True
            raise
        except (KeelError, OSError) as error:
            self.complete, self.why = False, str(error)[:300]
            raise
        self._read(line, printed)
        return printed

    def _read(self, line: list[str], printed: str) -> None:
        try:
            raw = crew._result(printed)
            usage = raw.get("usage") or {}
            total = float(raw.get("total_cost_usd") or 0)
        except (ValueError, TypeError, AttributeError):
            self.complete, self.why = False, "the answer could not be read"
            return
        # a continued session reports everything it has cost: count only what is new
        session = str(raw.get("session_id") or "")
        resumed = line[line.index("--resume") + 1] if "--resume" in line else ""
        before = self.billed.get(session, 0.0) if session and session == resumed else 0.0
        self.cost += total - before if total >= before else total
        self.billed[session] = max(total, before)
        written = int(usage.get("cache_creation_input_tokens") or 0)
        self.tokens_new += int(usage.get("input_tokens") or 0) + written
        if "cache_read_input_tokens" in usage:
            read = int(usage["cache_read_input_tokens"] or 0)
            self.tokens_cached = (self.tokens_cached or 0) + read
        self.tokens_out += int(usage.get("output_tokens") or 0)
        named = [line[line.index("--model") + 1]] if "--model" in line else []
        self.models |= set(raw.get("modelUsage") or named)
        text = str(raw.get("result") or raw.get("subtype") or "")
        self.why = text[:300]
        self.error = bool(raw.get("is_error")) or str(raw.get("subtype", "")).startswith("error")
        if "budget" in str(raw.get("subtype", "")):
            self.out_of_budget = True
        if not crew.MARKER.search(text) and crew.limit_reset(text) is not None:
            self.limited = True


# -- one run -------------------------------------------------------------------------------------------------------


def _plain(task: Task, way: Way, project: Path, meter: Meter) -> str:
    """One `claude -p` with the request: a crew worker's command without the guard's hook. What stopped it."""
    cfg = crew.Config(budget_usd=task.budget, model=way.model)
    line = crew.command(cfg, task.request, "", 0)
    at = line.index("--settings")
    del line[at : at + 2]
    try:
        meter(line, project, cfg.minutes * 60)
    except (subprocess.TimeoutExpired, KeelError, OSError):
        return "failed"
    if meter.out_of_budget:
        return "budget"
    return "failed" if meter.error or not meter.complete else "none"


def _hub(folder: Path, project: Path) -> Workspace:
    """A workspace for this run alone, with the project in it and the guard installed."""
    hub = Workspace.init(folder / ".keel", "Eval")
    install_tracker(hub)
    Toolbox(hub, client="eval").call(
        "add_item",
        {
            "collection": "projects",
            "id": PROJECT,
            "title": PROJECT,
            "description": "the project under evaluation",
            "path": PROJECT,
        },
    )
    guard.install(project, hub.root.resolve(), [sys.executable, "-P", "-m", "keel"])
    return Workspace.open(hub.root)


def _crew(task: Task, way: Way, hub: Workspace, meter: Meter) -> tuple[str, int]:
    """Run the crew to the end, answering for the owner: (what stopped it, answers given)."""
    job = crew_cli.add_task(hub, PROJECT, task.request, way.flow, client="eval")
    # a `Budget:` in the request's words must not raise the limit the owner said yes to
    crew.remember(hub.root, job, budget=None)
    checks = {PROJECT: task.crew_check} if task.crew_check else {}
    if checks:  # the owner's yes, kept in this run's own Keel home
        crew.allow(hub.root, "checks", PROJECT, task.crew_check)
    models = {role: way.model for role in team.MODELS} if way.model else {}
    answers = questions = 0
    for _ in range(MAX_ROUNDS):
        left = task.budget - meter.cost
        if left <= 0:
            return "budget", answers
        spent = float(crew.load_state(hub.root).get(job, {}).get("cost", 0))
        # an answer restarts the crew's count, so the limit given to it is what this run has left
        cfg = crew.Config(model=way.model, models=models, budget_usd=spent + left, checks=checks)
        results = crew.run_round(hub, cfg, meter, lambda _task, _message: None)
        status = results.get(job, "")
        if meter.limited or status == "limited":  # nothing about the way of working
            meter.limited = True
            return "limit", answers
        if meter.timed_out:  # what it cost is unknown, so the limit cannot be held after it
            return "failed", answers
        if not status or status.startswith("not started"):
            why = status or crew.pick(hub, 1)[1].get(job, "nothing to run")
            if not meter.turns:
                raise KeelError(f"the crew could not start: {why}")
            return "failed", answers
        if status == "done":
            return "none", answers
        entry = crew.load_state(hub.root).get(job, {})
        if status == "approval":
            # after the reviewer's last round, take the work as it is: the check is the judge
            if not crew.approve(hub, job, "asis" if entry.get("held_back") else ""):
                return "failed", answers
            answers += 1
        elif status == "waiting":
            if meter.out_of_budget or meter.cost >= task.budget:
                return "budget", answers
            if int(entry.get("failures", 0)) >= cfg.max_failures or questions >= MAX_QUESTIONS:
                return "failed", answers
            if not crew.answer(hub, job, ANSWER):
                return "failed", answers
            questions += 1
            answers += 1
    return "failed", answers


def _one(
    task: Task, way: Way, commit: str, run: crew.Runner, keep: bool, say: Say
) -> dict[str, Any]:
    folder = Path(tempfile.mkdtemp(prefix="keel-eval-")).resolve()
    try:
        project = folder / PROJECT
        with _apart(folder / "home"):
            base = _copy(task, commit, project)
            meter = Meter(run)
            answers = 0
            if way.flow == "plain":
                started = time.monotonic()
                stopped = _plain(task, way, project, meter)
            else:
                hub = _hub(folder, project)
                started = time.monotonic()
                stopped, answers = _crew(task, way, hub, meter)
            seconds = round(time.monotonic() - started)
            # no result about the way of working when the model could not be used at all
            if meter.limited:
                raise KeelError(
                    "Claude's usage limit is used up, or it could not be reached; run this again later"
                )
            if not meter.tokens_out and not meter.timed_out:
                raise KeelError(f"claude did no work: {meter.why}")
            try:
                files, lines = _changes(project, base, folder)
            except KeelError:
                files, lines = 0, 0
                stopped = "failed"  # the copy's git no longer works
            broke = _check(task, project)
        row: dict[str, Any] = {
            "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "task": task.name,
            "way": way.name,
            "models": sorted(meter.models),
            "keel": __version__,
            "passed": not broke,
            "cost_usd": round(meter.cost, 4),
            "tokens_new": meter.tokens_new,
            "tokens_cached": meter.tokens_cached,
            "tokens_out": meter.tokens_out,
            "seconds": seconds,
            "turns": meter.turns,
            "answers": answers,
            "files": files,
            "lines": lines,
            "stopped_by": stopped,
        }
        if not meter.complete:
            row["cost_complete"] = False
        return row
    finally:
        if keep:
            say(f"  kept: {folder / PROJECT}")
        else:
            shutil.rmtree(folder, ignore_errors=True)


def _before(task: Task, commit: str) -> str:
    """The check on the untouched project: empty when it already passes."""
    with tempfile.TemporaryDirectory(prefix="keel-eval-") as name:
        folder = Path(name).resolve()
        with _apart(folder / "home"):
            _copy(task, commit, folder / PROJECT)
            return _check(task, folder / PROJECT)


def _plan(task: Task, commit: str, ways: list[Way], times: int) -> str:
    where = f"git repository at {commit[:10]}, cloned" if task.is_git else "folder, copied"
    most = task.budget * len(ways) * times
    hidden = f", after copying {task.hidden.name}/ over the result" if task.hidden else ""
    return "\n".join(
        [
            f"Task     {task.name}: {task.title}",
            f"Project  {task.repo} ({where}; uncommitted changes are not included)"
            if task.is_git
            else f"Project  {task.repo} ({where})",
            f"Ways     {', '.join(w.name for w in ways)}; {times} time(s) each: {len(ways) * times} run(s)",
            f"Check    {shlex.join(task.check)}{hidden}",
            *([f"Crew     checks its turns with: {task.crew_check}"] if task.crew_check else []),
            f"Cost     at most about ${most:.2f}: ${task.budget:.2f} for each run "
            "(the last call of a run can go a little over)",
            "The agents and the check run on this computer, as you.",
        ]
    )


def _ask(question: str) -> bool:
    try:
        return input(question).strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def evaluate(
    folder: Path,
    ways: list[Way],
    *,
    out: Path,
    run: crew.Runner,
    times: int = 1,
    confirm: Callable[[str], bool] = _ask,
    keep: bool = False,
    say: Say = print,
) -> list[dict[str, Any]]:
    """Say what will run, ask, run each way `times` times and record each run as it ends."""
    if os.environ.get("KEEL_ACTOR") == crew.TAG:
        raise KeelError("only the owner starts an evaluation: it spends money")
    if times < 1:
        raise ValidationError("--times must be 1 or more")
    task = load_task(folder)
    commit = _commit_of(task) if task.is_git else ""
    say(_plan(task, commit, ways, times))
    say(f"Results  {out}")
    if not confirm("Run it? [y/N] "):
        say("Nothing was run.")
        return []
    before = _before(task, commit)
    if "could not be run" in before:
        raise KeelError(f"the check does not work, so nothing was run: {before}")
    if not before:
        say("WARNING: the check passes before any work, so a pass says nothing about the work.")
    rows = []
    # a turn of each way after the other, so that a slow or limited hour falls on all of them alike
    for number in range(1, times + 1):
        for way in ways:
            say(f"{task.name} · {way.name} · run {number} of {times} ...")
            row = _one(task, way, commit, run, keep, say)
            if not before:
                row["passes_before"] = True
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
            rows.append(row)
            say(
                f"  {'passed' if row['passed'] else 'NOT passed'} · ${row['cost_usd']:.4f} · "
                f"{row['seconds']}s · {row['turns']} turn(s)"
                + ("" if row["stopped_by"] == "none" else f" · stopped by {row['stopped_by']}")
                + f" · {', '.join(row['models'])}"
            )
    return rows


# -- what it came to -----------------------------------------------------------------------------------------------


def _rows(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    needed = {"task", "way", "passed", "cost_usd", "tokens_new", "tokens_out", "seconds"}
    for line in lines:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict) and needed <= set(row):
                found.append(row)
    return found


def _median(values: list[Any]) -> float | None:
    known = [v for v in values if isinstance(v, int | float)]
    return round(statistics.median(known), 4) if known else None


def summary(root: Path, results: Path | None = None) -> list[dict[str, Any]]:
    """One row for each task and way, from the workspace at `root` (or another results file): how many runs, how many
    passed, and the medians of cost, tokens and minutes. `enough` is False under 5 runs."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in _rows(results or root / RESULTS):
        groups.setdefault((str(row["task"]), str(row["way"])), []).append(row)
    found = []
    for (task, way), rows in sorted(groups.items()):
        stopped: dict[str, int] = {}
        for row in rows:
            if (by := str(row.get("stopped_by", "none"))) != "none":
                stopped[by] = stopped.get(by, 0) + 1
        seconds = _median([row["seconds"] for row in rows])
        found.append(
            {
                "task": task,
                "way": way,
                "runs": len(rows),
                "passed": sum(row["passed"] is True for row in rows),
                "cost_usd": _median(
                    [r["cost_usd"] for r in rows if r.get("cost_complete") is not False]
                ),
                "tokens_new": _median([row["tokens_new"] for row in rows]),
                "tokens_cached": _median([row.get("tokens_cached") for row in rows]),
                "tokens_out": _median([row["tokens_out"] for row in rows]),
                "minutes": None if seconds is None else round(seconds / 60, 2),
                "stopped": stopped,
                "models": sorted({m for row in rows for m in row.get("models", [])}),
                "passes_before": any(row.get("passes_before") for row in rows),
                "enough": len(rows) >= FEW,
                "last": max(str(row.get("at", "")) for row in rows),
            }
        )
    return found


def _count(value: float | None) -> str:
    if value is None:
        return "?"
    return f"{value / 1000:.1f}k" if value >= 1000 else f"{value:.0f}"


def table(found: list[dict[str, Any]]) -> list[str]:
    if not found:
        return ["No runs yet: keel eval run <task folder> --ways plain,quick"]
    head = ("task", "way", "runs", "passed", "cost $", "new in", "cached", "out", "min")
    body = [
        (
            row["task"],
            row["way"],
            str(row["runs"]),
            f"{row['passed']}/{row['runs']}",
            "?" if row["cost_usd"] is None else f"{row['cost_usd']:.3f}",
            _count(row["tokens_new"]),
            _count(row["tokens_cached"]),
            _count(row["tokens_out"]),
            "?" if row["minutes"] is None else f"{row['minutes']:.1f}",
        )
        for row in found
    ]
    widths = [max(len(line[i]) for line in [head, *body]) for i in range(len(head))]
    lines = [
        "  ".join(
            text.ljust(width) if i < 2 else text.rjust(width)
            for i, (text, width) in enumerate(zip(line, widths, strict=True))
        )
        for line in [head, *body]
    ]
    lines.append("Cost, tokens and minutes are medians of one run.")
    if few := [f"{r['task']} {r['way']} ({r['runs']})" for r in found if not r["enough"]]:
        lines.append(
            f"Too few to conclude, under {FEW} runs: {', '.join(few)}. A difference there may be chance."
        )
    if weak := sorted({r["task"] for r in found if r["passes_before"]}):
        lines.append(
            f"The check of {', '.join(weak)} passed before any work: its passes say little."
        )
    return lines


# -- the command line ----------------------------------------------------------------------------------------------


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    top = commands.add_parser(
        "eval",
        help="do the same task in two or more ways, check each by code, and compare what they cost",
        description="A task is a folder with a task.json (see docs/evals.md). Every run is in a fresh copy of the "
        "project with no remote; the real project is not touched. Real runs cost money: Keel says how much at most "
        "and asks first.",
    )
    sub = top.add_subparsers(dest="eval_command", required=True)
    go = sub.add_parser("run", parents=parents, help="run a task in each way and record the result")
    go.add_argument("task", help="the task folder")
    go.add_argument(
        "--ways", required=True, help="comma-separated: plain, quick, full, auto; a model as quick:haiku"
    )  # fmt: skip
    go.add_argument("--times", type=int, default=1, help="runs of each way (default 1)")
    go.add_argument("--yes", action="store_true", help="do not ask before running")
    go.add_argument("--keep", action="store_true", help="leave the copies, to look at the results")
    go.add_argument("--out", help=f"results file or folder (default: the workspace's {RESULTS})")
    report = sub.add_parser("report", parents=parents, help="a table by task and way")
    report.add_argument("--task", help="only this task")
    report.add_argument("--out", help="read this results file or folder")


def _results(out: str | None, workspace: Callable[[], Path]) -> Path:
    if not out:
        return workspace().resolve() / RESULTS
    path = Path(out).expanduser().resolve()
    return path / "results.jsonl" if path.is_dir() else path


def run(args: argparse.Namespace, workspace: Callable[[], Path]) -> int:
    path = _results(args.out, workspace)
    if args.eval_command == "report":
        found = summary(path.parent, path)
        if args.task:
            found = [row for row in found if row["task"] == args.task]
        print(
            json.dumps(found, indent=2) if getattr(args, "json", False) else "\n".join(table(found))
        )
        return 0
    rows = evaluate(
        Path(args.task).expanduser(),
        parse_ways(args.ways),
        out=path,
        run=crew.run_claude,
        times=args.times,
        confirm=(lambda _question: True) if args.yes else _ask,
        keep=args.keep,
    )
    return 0 if rows else 1
