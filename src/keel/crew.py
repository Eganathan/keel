"""The crew: headless agents work the todos tagged `crew`, one per project, and ask only when they must.

The loop is plain code. It picks the work, runs one agent per project in parallel, reads the last line of each answer
(`CREW: DONE`, `CREW: QUESTION` or `CREW: FAILED`), records it on the item and goes on. It asks the owner for four
things only: a question that is theirs to answer, a spent budget, the same task failing again and again, or (in the
status) a task that cannot be run at all. An answer resumes the same agent session, and is kept so later tasks of that
project start knowing it.

What keeps unattended work safe: a task runs only when the owner tagged it, in a repository with the guard installed
and nothing uncommitted; the agent may use only the listed tools; it can commit but the guard refuses its push; and a
finished task goes to testing, not to done."""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel import guard, lifecycle, smriti
from keel.errors import KeelError
from keel.model import Item
from keel.projects import item_folder, project_paths
from keel.store import Workspace
from keel.work import released

TAG = "crew"
TODOS = "todos"
MARKER = re.compile(r"^\W{0,3}CREW:\s*(DONE|QUESTION|FAILED)\b[:\s-]*", re.MULTILINE)
RUNNABLE = {"", "retry", "answered"}
DEFAULT_TOOLS = [
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "Bash(ls:*)",
    "Bash(git status:*)",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    "Bash(git show:*)",
    "Bash(git add:*)",
    "Bash(git commit:*)",
    "Bash(npm test:*)",
    "Bash(npm run:*)",
    "Bash(uv run:*)",
    "Bash(hugo:*)",
]


@dataclass
class Config:
    max_parallel: int = 3
    budget_usd: float = -1  # per task; -1 is no limit
    max_failures: int = 3
    minutes: int = 30  # one agent turn
    model: str = ""
    permission_mode: str = "acceptEdits"
    allowed_tools: list[str] = field(default_factory=lambda: list(DEFAULT_TOOLS))


@dataclass
class Outcome:
    kind: str  # done, question or failed
    text: str
    session: str = ""
    cost: float = 0.0


# An agent turn: (command, folder, timeout in seconds) -> what `claude -p --output-format json` printed.
Runner = Callable[[list[str], Path, int], str]
Tell = Callable[[str, str], None]  # (task id, message)


def config_path(root: Path) -> Path:
    return root / "crew" / "config.json"


def load_config(root: Path) -> Config:
    try:
        raw = json.loads(config_path(root).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    base = Config()
    if not isinstance(raw, dict) or set(raw) - set(vars(base)):
        raise ValueError(f"crew/config.json may only set: {', '.join(vars(base))}")
    for name, value in raw.items():
        want = (int, float) if name == "budget_usd" else type(getattr(base, name))
        if not isinstance(value, want):
            raise ValueError(f"crew/config.json: {name} has the wrong kind of value")
    return Config(**raw)


# -- what is remembered --------------------------------------------------------------------------------------------


def state_path(root: Path) -> Path:
    return root / "local" / "crew.json"


def load_state(root: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def remember(root: Path, task: str, **changes: Any) -> None:
    state = load_state(root)
    state[task] = {**state.get(task, {}), **changes}
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    draft.replace(path)


def learnings_path(root: Path) -> Path:
    return root / "crew" / "learnings.jsonl"


def learned(root: Path, project: str, limit: int = 10) -> list[str]:
    try:
        lines = learnings_path(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            if row["project"] == project:
                out.append(f"Asked: {row['question']} / The owner said: {row['answer']}")
        except (ValueError, KeyError, TypeError):
            continue
    return out[-limit:]


def answer(workspace: Workspace, task: str, text: str) -> bool:
    """The owner's answer to a waiting task. False if nothing was waiting on it."""
    entry = load_state(workspace.root).get(task, {})
    if entry.get("status") != "waiting" or not text.strip():
        return False
    project = str(workspace.get_item(TODOS, task).fields.get("project") or "")
    row = {"project": project, "question": entry.get("question", ""), "answer": text.strip()}
    path = learnings_path(workspace.root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    remember(workspace.root, task, status="answered", answer=text.strip(), failures=0, cost=0)
    return True


# -- choosing the work ---------------------------------------------------------------------------------------------


def tasks(workspace: Workspace) -> list[Item]:
    """The tagged todos that are not finished or waiting for the owner's check."""
    return [
        item
        for item in workspace.list_items(TODOS, skip_invalid=True)
        if TAG in item.tags and item.state not in {"testing", "done", "archived"}
    ]


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def blocker(workspace: Workspace, item: Item, resuming: bool) -> str:
    """Why this task cannot be run now, or nothing."""
    project = str(item.fields.get("project") or "")
    if project not in project_paths(workspace):
        return "it has no project with a folder"
    folder = item_folder(workspace, item)
    if not _git(folder, "rev-parse", "--git-dir"):
        return f"{folder.name} is not a git repository"
    hooks = guard.hooks_folder(folder)
    for name in guard.HOOKS:
        path = hooks / name
        if not path.is_file() or guard.MARK not in path.read_text(errors="replace"):
            return f"the guard is not installed there (keel guard install {folder})"
    if not resuming and _git(folder, "status", "--porcelain"):
        return f"{folder.name} has uncommitted changes, which an agent would mix into its own"
    return ""


def pick(workspace: Workspace, limit: int) -> tuple[list[Item], dict[str, str]]:
    """The tasks to run now (one per project) and why each other one is held back."""
    state = load_state(workspace.root)
    chosen: list[Item] = []
    held: dict[str, str] = {}
    busy: set[str] = set()
    queue = sorted(tasks(workspace), key=lambda i: (str(i.fields.get("priority") or "P9"), i.id))
    for item in queue:
        status = str(state.get(item.id, {}).get("status", ""))
        project = str(item.fields.get("project") or "")
        if status == "done":  # it is not in testing any more: the owner sent it back
            status = ""
        if status not in RUNNABLE:
            held[item.id] = status
        elif project in busy or len(chosen) >= limit:
            held[item.id] = "next"
        elif why := blocker(workspace, item, resuming=bool(status)):
            held[item.id] = why
        else:
            chosen.append(item)
            busy.add(project)
    return chosen, held


# -- one agent turn ------------------------------------------------------------------------------------------------

RULES = """You are working alone on one task; nobody is watching the screen. Decide for yourself, using sensible
defaults, and finish the task. Read the project's own instructions first. Run its tests. Commit your work locally,
naming the files you add, with no AI attribution line. Never push, never create or rename a branch.
Ask only if you cannot go on without something that only the owner knows or may decide.
End your reply with exactly one of these, on its own line:
CREW: DONE <one line saying what changed and what was run>
CREW: QUESTION <the question, with the choices and the one you recommend>
CREW: FAILED <why>"""


def prompt(workspace: Workspace, item: Item, entry: dict[str, Any]) -> str:
    if entry.get("session"):
        if entry.get("status") == "answered":
            return f"The owner answered: {entry.get('answer', '')}\n\nCarry on. {RULES}"
        return f"The last attempt did not finish: {entry.get('question', '')}\n\nCarry on. {RULES}"
    parts = [RULES, f"Task: {item.title}", item.description]
    project = str(item.fields.get("project") or "") or None
    if (memory := smriti.memory(project)) and "error" not in memory:
        parts.append("\n".join(smriti.lines(memory)))
    if notes := str(item.fields.get("notes") or ""):
        parts.append(f"Notes so far:\n{notes}")
    if past := learned(workspace.root, str(item.fields.get("project") or "")):
        parts.append("What the owner has decided before:\n" + "\n".join(past))
    if entry.get("answer"):
        parts.append(f"The owner answered: {entry['answer']}")
    return "\n\n".join(parts)


def command(cfg: Config, text: str, session: str, spent: float) -> list[str]:
    hook = {"type": "command", "command": guard.CLAUDE_COMMAND, "timeout": 10}
    settings = {"hooks": {"PreToolUse": [{"matcher": guard.CLAUDE_MATCHER, "hooks": [hook]}]}}
    line = ["claude", "-p", text, "--output-format", "json"]
    line += ["--permission-mode", cfg.permission_mode]
    line += ["--allowedTools", ",".join(cfg.allowed_tools)]
    line += ["--settings", json.dumps(settings)]
    if cfg.model:
        line += ["--model", cfg.model]
    if cfg.budget_usd >= 0:
        line += ["--max-budget-usd", f"{max(cfg.budget_usd - spent, 0.01):.2f}"]
    if session:
        line += ["--resume", session]
    return line


def run_claude(line: list[str], folder: Path, seconds: int) -> str:
    done = subprocess.run(
        line,
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=seconds,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "KEEL_ACTOR": "crew"},
    )
    if not done.stdout.strip():
        raise KeelError(f"the agent printed nothing (exit {done.returncode}): {done.stderr[-300:]}")
    return done.stdout


def read_outcome(printed: str) -> Outcome:
    try:
        raw = json.loads(printed)
        text = str(raw.get("result") or raw.get("subtype") or "")
        session = str(raw.get("session_id") or "")
        cost = float(raw.get("total_cost_usd") or 0)
    except (ValueError, TypeError, AttributeError):
        return Outcome("failed", "the agent's answer could not be read")
    found = list(MARKER.finditer(text))
    if not found:
        return Outcome("failed", f"no CREW line in the answer: {text[-300:]}", session, cost)
    last = found[-1]
    return Outcome(last.group(1).lower(), text[last.end() :].strip()[:1500], session, cost)


def turn(cfg: Config, line: list[str], folder: Path, run: Runner) -> Outcome:
    try:
        return read_outcome(run(line, folder, cfg.minutes * 60))
    except subprocess.TimeoutExpired:
        return Outcome("failed", f"it ran past {cfg.minutes} minutes")
    except (KeelError, OSError) as error:
        return Outcome("failed", str(error)[:400])


# -- recording what happened ----------------------------------------------------------------------------------------


def _note(workspace: Workspace, task: str, text: str) -> None:
    # a note that cannot be written must not lose the outcome
    with contextlib.suppress(KeelError):
        lifecycle.add_note(
            workspace,
            workspace.get_collection(TODOS),
            task,
            actor=TAG,
            now=datetime.datetime.now().astimezone(),
            text=text[: lifecycle.NOTE_CAP],
        )


def settle(workspace: Workspace, item: Item, got: Outcome, cfg: Config, tell: Tell) -> str:
    """Write one outcome down and say what the task is now."""
    root = workspace.root
    entry = load_state(root).get(item.id, {})
    spent = float(entry.get("cost", 0)) + got.cost
    session = got.session or str(entry.get("session", ""))
    kind, text = got.kind, got.text
    if kind == "done" and _git(item_folder(workspace, item), "status", "--porcelain"):
        kind, text = "failed", "it said done but left uncommitted changes"
    failures = int(entry.get("failures", 0)) + (kind == "failed")
    ask = ""
    if kind == "done":
        status = "done"
        _note(workspace, item.id, f"Done, for you to check: {text}")
        try:
            workspace.move_through(TODOS, item.id, "testing")
        except KeelError as error:  # a rule of the workflow: say so instead of running it again
            status, ask = "waiting", f"The work is committed but it cannot go to testing: {error}"
    elif kind == "question":
        status, ask = "waiting", text
    elif 0 <= cfg.budget_usd <= spent:
        status, ask = "waiting", f"The budget of ${cfg.budget_usd:.2f} is spent. {text} Go on?"
    elif failures >= cfg.max_failures:
        status, ask = "waiting", f"It failed {failures} times. Last: {text} What should it do?"
    else:
        status = "retry"
    question = ask or (text if status == "retry" else "")
    remember(
        root,
        item.id,
        status=status,
        session=session,
        cost=round(spent, 4),
        failures=failures,
        question=question,
    )
    if ask:
        _note(workspace, item.id, f"Waiting for you: {ask}")
        tell(item.id, f"Keel crew: {item.title}\n\n{ask}\n\nReply to this message to answer.")
    return status


def run_round(workspace: Workspace, cfg: Config, run: Runner, tell: Tell) -> dict[str, str]:
    """Run one agent for each project that has work, together, and record each as it ends."""
    chosen, _ = pick(workspace, cfg.max_parallel)
    results: dict[str, str] = {}
    if not chosen:
        return results
    todos = workspace.get_collection(TODOS)
    with ThreadPoolExecutor(max_workers=len(chosen)) as pool:
        running = {}
        for item in chosen:
            entry = load_state(workspace.root).get(item.id, {})
            folder = item_folder(workspace, item)
            text = prompt(workspace, item, entry)
            line = command(cfg, text, str(entry.get("session", "")), float(entry.get("cost", 0)))
            try:
                item, _suggested = lifecycle.start(
                    workspace,
                    todos,
                    item.id,
                    actor=TAG,
                    now=datetime.datetime.now().astimezone(),
                    minutes=cfg.minutes + 5,
                    branch=_git(folder, "branch", "--show-current") or "-",
                )
            except KeelError as error:  # someone else is on it
                results[item.id] = f"not started: {error}"
                continue
            running[pool.submit(turn, cfg, line, folder, run)] = item
        for future in as_completed(running):
            item = running[future]
            fresh = workspace.get_item(TODOS, item.id)
            results[item.id] = settle(workspace, fresh, future.result(), cfg, tell)
            # the turn is over: the owner can move the item without fighting a claim
            workspace.update_item(released(workspace.get_item(TODOS, item.id)))
    return results
