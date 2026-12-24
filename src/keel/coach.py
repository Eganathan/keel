"""The prompt coach: before a new crew job, code marks a short rubric in what the owner wrote; when something is
missing a cheap model tightens the wording; the owner reads, edits and sends. The coach has no tools, never starts a
job and never fills in what it was not told. Reviews and what was sent are kept in `crew/coach.jsonl`, which is also
where the report comes from."""

from __future__ import annotations

import datetime
import fnmatch
import re
import secrets
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel import backlog, crew, team
from keel.errors import ConflictError, KeelError, ValidationError
from keel.projects import check_project, project_dir, project_paths
from keel.scrub import Scrubber
from keel.store import Workspace

SECONDS = 60
MUST_NOT = "no pushes, no new branches"
EXAMPLES = 5
MODEL_WRITES = ("goal", "files", "done", "check")  # Keel writes the rest itself
TREND = 10  # the last this many prompts are compared with as many before them
FILES_CAP = 6000  # characters of the project's file list shown to the coach


@dataclass(frozen=True)
class Rule:
    name: str
    title: str
    changes: bool  # asked only of a job that changes files
    means: str


RUBRIC = (
    Rule("goal", "Goal", False, "one sentence: what should be true afterwards"),
    Rule("project", "Project", False, "which project"),
    Rule("files", "Files", True, "the paths that may change, or `any`"),
    Rule("done", "Done when", False, "what the owner will check"),
    Rule("check", "Check", True, "the command that proves it"),
    Rule("budget", "Budget", False, "$ and a number"),
    Rule("date", "Date", False, "the date"),
    Rule("mustnot", "Must not", True, "what must not happen"),
)
TITLES = {rule.name: rule.title for rule in RUBRIC}

_LABEL = re.compile(
    r"^[ \t]*(?:[-*#>][ \t]*)?(?:\*\*)?(goal|project|files|done when|check|budget|date|must not)(?:\*\*)?"
    r"[ \t]*:(?:\*\*)?[ \t]*(.*)$",
    re.IGNORECASE,
)
TAG = re.compile(r"(?<![\w.@])@(?:[a-z]+:)?\w[\w-]*(?:\.[\w-]+)*")
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# money only: after a `$`, or a bare number with nothing but a currency or punctuation after it, so that
# "30 minutes" and "10k tokens" set no limit
_AMOUNT = re.compile(
    rf"\$\s*({_NUMBER})(?!\w|[.,]\d)|({_NUMBER})(?=\s*(?:usd\b|dollars?\b|$|[.;](?!\d)|\(|,(?!\d)))",
    re.IGNORECASE,
)
_EXTENSION = re.compile(r"[\w-]\.[A-Za-z][A-Za-z0-9]{0,7}$")
_REASONS = re.compile(r"(?im)^[ \t#*]*reasons\b[ \t*]*:?[ \t*]*$|^[ \t#*]*reasons[ \t*]*:")


# -- reading what was written ----------------------------------------------------------------------------------------


def _blocks(lines: list[str]) -> list[tuple[str, int, int, str]]:
    """Each labelled line as (name, first line, line after it, value). A label with nothing after it takes the
    indented or bulleted lines below."""
    names = {rule.title.lower(): rule.name for rule in RUBRIC}
    found = []
    for at, line in enumerate(lines):
        if not (match := _LABEL.match(line)):
            continue
        value, end = match[2].strip().strip("*").strip(), at + 1
        if not value:
            below = []
            while end < len(lines) and lines[end].startswith((" ", "\t", "-", "*")):
                if _LABEL.match(lines[end]):
                    break
                below.append(lines[end].strip().lstrip("-* "))
                end += 1
            value = "\n".join(below).strip()
        found.append((names[match[1].lower()], at, end, value))
    return found


def fields(text: str) -> dict[str, str]:
    """The labelled lines; the first of each name counts."""
    found: dict[str, str] = {}
    for name, _at, _end, value in _blocks(text.splitlines()):
        found.setdefault(name, value)
    return found


def _given(value: str) -> bool:
    return value.strip().strip("`.") not in {"", "?"}


def goal(text: str) -> str:
    value = fields(text).get("goal", "")
    return " ".join(value.split()) if _given(value) else ""


def _paths(value: str) -> list[str]:
    """The paths in a `Files:` value. A part that is one word is a path; in a sentence, only what looks like one."""
    found = []
    for part in re.split(r"[,;\n]+", value):
        words = [w.strip("`'\"()[]:").removeprefix("./") for w in part.split()]
        words = [w.rstrip(".") for w in words if w.strip(".?")]
        if words and words[0].lower() == "any":
            return ["any"]
        found += [
            w for w in words if len(words) == 1 or "/" in w or "*" in w or _EXTENSION.search(w)
        ]
    return list(dict.fromkeys(found))


def _exists(folder: Path, path: str) -> bool:
    try:
        if "*" in path:
            return any(folder.glob(path))
        full = (folder / path).resolve()
        return full.is_relative_to(folder.resolve()) and full.exists()
    except (OSError, ValueError, NotImplementedError):
        return False


def terms(text: str) -> dict[str, Any]:
    """What the job's own words set for it: the files it may change and its spending limit."""
    said = fields(text)
    paths = _paths(said.get("files", ""))
    amount = _AMOUNT.match(said.get("budget", ""))
    return {
        "allowed": [] if paths == ["any"] else paths,
        "budget": float((amount[1] or amount[2]).replace(",", "")) if amount else None,
    }


def outside(files: list[str], allowed: list[str]) -> list[str]:
    """The changed files that `Files:` did not name. Nothing named: nothing to say."""
    if not allowed:
        return []
    return [
        name
        for name in files
        if not any(
            name == a or name.startswith(a.rstrip("/") + "/") or fnmatch.fnmatch(name, a)
            for a in allowed
        )
    ]


# -- marking it ------------------------------------------------------------------------------------------------------


@dataclass
class Facts:
    """What Keel knows without being told."""

    project: str
    changes: bool  # the job may change files
    folder: Path | None
    check: str
    budget: float
    today: str
    backlog: list[tuple[str, str]]  # (title, acceptance) of each backlog item named


def facts(ws: Workspace, project: str, text: str, flow: str) -> Facts:
    where = project_paths(ws).get(project)
    folder = project_dir(ws) / where if where else None
    cfg = crew.load_config(ws.root)
    check = team.check_command(folder, cfg.checks.get(project, "")) if folder else []
    named = backlog.resolve(ws, text, reopen=True)
    return Facts(
        project,
        flow != "research",
        folder,
        " ".join(check),
        cfg.budget_usd,
        datetime.date.today().isoformat(),
        [(i.title, str(i.masked_fields().get("acceptance") or "")) for i in named],
    )


def _one_sentence(line: str) -> bool:
    return len(line) < 200 and len(line.split()) >= 3 and not re.search(r"[.!?]\s+\S", line)


def _first_line(text: str) -> str:
    """The first line with words of its own, unless a labelled line comes first."""
    for line in text.splitlines():
        if _LABEL.match(line):
            return ""
        if words := TAG.sub("", line).strip().strip("#*- "):
            return " ".join(words.split())
    return ""


def _mentioned(folder: Path | None, text: str) -> list[str]:
    if folder is None:
        return []
    words = (w.rstrip(".") for w in re.findall(r"[\w./-]+", TAG.sub("", text)))
    return [w for w in words if ("/" in w or _EXTENSION.search(w)) and _exists(folder, w)]


def _known(name: str, text: str, said: dict[str, str], known: Facts) -> tuple[str, str]:
    """(state, value) of one item: `said` by the owner, `filled` by Keel, or `missing`."""
    value = said.get(name, "")
    if _given(value) and (name != "budget" or _AMOUNT.match(value)):
        return "said", value
    if name == "goal":
        line = "" if name in said else _first_line(text)
        if _one_sentence(line):
            return "said", line
        if name not in said and known.backlog:
            return "said", known.backlog[0][0]
    elif name == "project" and known.project:
        tagged = re.search(rf"@(?:project:)?{re.escape(known.project)}(?![\w-])", text)
        return "said" if tagged else "filled", known.project
    elif name == "files" and name not in said:
        if paths := _mentioned(known.folder, text):
            return "said", ", ".join(paths)
    elif name == "done":
        if accepted := "\n".join(a for _title, a in known.backlog if a):
            return "said", accepted
    elif name == "check" and known.check:
        return "filled", known.check
    elif name == "budget":
        return "filled", f"${known.budget:g}" if known.budget >= 0 else "no limit"
    elif name == "date":
        return "filled", known.today
    elif name == "mustnot":
        return "filled", MUST_NOT
    return "missing", ""


def score(text: str, known: Facts) -> list[dict[str, Any]]:
    said = fields(text)
    items = []
    for rule in RUBRIC:
        if rule.changes and not known.changes:
            continue
        state, value = _known(rule.name, text, said, known)
        unknown = []
        if rule.name == "files" and state == "said" and known.folder:
            unknown = [p for p in _paths(value) if p != "any" and not _exists(known.folder, p)]
        items.append(
            {
                "name": rule.name,
                "title": rule.title,
                "state": state,
                "value": value,
                "unknown": unknown,
            }
        )
    return items


def missing(items: list[dict[str, Any]]) -> list[str]:
    return [item["name"] for item in items if item["state"] == "missing"]


# -- the review ------------------------------------------------------------------------------------------------------


def _set(text: str, name: str, value: str | None) -> str:
    """Put `value` on the labelled line of `name`, adding the line if need be; None takes it away."""
    lines = text.splitlines()
    new = [] if value is None else [f"{TITLES[name]}: {value}"]
    for found, at, end, _value in _blocks(lines):
        if found == name:
            return "\n".join([*lines[:at], *new, *lines[end:]])
    return "\n".join([*lines, *new])


def _finish(rewrite: str, draft: str, known: Facts, before: list[dict[str, Any]]) -> str:
    """The rewrite as the owner sees it: nothing invented, no tag lost, what Keel knows written in and what nobody
    said left at `?`."""
    said, was = fields(rewrite), terms(draft)
    check = said.get("check", "").strip("`")
    if _given(check) and check not in draft and check != known.check:
        rewrite = _set(rewrite, "check", "?")
    budget = terms(rewrite)["budget"]
    if budget is not None and budget not in {was["budget"], known.budget}:
        rewrite = _set(rewrite, "budget", "?")
    if "date" in said and "date" not in fields(draft):
        rewrite = _set(rewrite, "date", None)
    for item in before:
        name = item["name"]
        if name == "project":
            continue
        line = fields(rewrite).get(name)
        # what the owner said is never lost, whatever the model made of it (acceptance stays with its backlog item)
        dropped = item["state"] == "said" and not _given(line or "")
        if dropped and (name != "done" or name in fields(draft)):
            rewrite = _set(rewrite, name, item["value"])
        if item["state"] == "filled" and not _given(line or ""):
            rewrite = _set(rewrite, name, None if item["value"] == "no limit" else item["value"])
    for item in score(rewrite, known):
        name = item["name"]
        line = fields(rewrite).get(name)
        if item["state"] == "missing" and line is None:
            rewrite = _set(rewrite, name, "?")
        elif item["state"] != "missing" and line is not None and not _given(line):
            rewrite = _set(rewrite, name, None)
    said_again = goal(rewrite)
    if said_again:  # a model that repeats the goal under the labels
        rewrite = "\n".join(line for line in rewrite.splitlines() if line.strip() != said_again)
    for tag in dict.fromkeys(TAG.findall(draft)):
        if tag not in TAG.findall(rewrite):
            rewrite = f"{rewrite}\n{tag}"
    return rewrite.strip()


def _asked(ws: Workspace, draft: str, known: Facts, gaps: list[str]) -> str:
    asked_for = [r for r in RUBRIC if r.name in MODEL_WRITES and (known.changes or not r.changes)]
    labels = "\n".join(f"{r.title}: {r.means}" for r in asked_for)
    listed = crew._git(known.folder, "ls-files") if known.folder else ""
    parts = [
        "You tighten a prompt before a coding agent gets it. Answer with these labelled lines, then only the details "
        "of the draft that fit no label (never the draft again), then a line `Reasons:` and at most four short bullets on what you "
        f"changed. Nothing else.\n{labels}",
        "Keep the owner's meaning and words; be plain and short, and lose no detail. What the draft asks to be done is "
        "the goal, even when it is worded as an action. Never invent: when the draft, the files, the backlog item and the earlier edits do not tell you "
        "something, write `?` after its label. Name only files from the list. Keep every @tag exactly as written. "
        "Do not do the task.",
        f"Project: {known.project}\nMissing from the draft: {', '.join(TITLES[g] for g in gaps)}",
        f"Files of the project:\n{listed[:FILES_CAP]}",
    ]
    for title, accepted in known.backlog:
        parts.append(f"Backlog item named: {title}\nAcceptance: {accepted or '?'}")
    for before, after in _edits(ws.root):
        parts.append(f"Earlier you wrote:\n{before}\nThe owner sent this instead:\n{after}")
    parts.append(f"The draft:\n{draft}")
    return Scrubber(ws).text("\n\n".join(parts))


def _rewrite(ws: Workspace, text: str, run: crew.Runner) -> tuple[str, list[str]]:
    """One call to the cheap model, in an empty folder so that no project's instructions are loaded."""
    model = team.plain_name(crew.load_config(ws.root).models.get("coach") or team.MODELS["coach"])
    line = ["claude", "-p", text, "--output-format", "json", "--model", model]
    line += ["--tools", "", "--strict-mcp-config", "--setting-sources", ""]
    with tempfile.TemporaryDirectory() as empty:
        printed = run(line, Path(empty), SECONDS)
    raw = crew._result(printed)
    answer = str(raw.get("result") or "").replace("```", "").strip()
    if crew.limit_reset(answer) is not None:
        raise KeelError("Claude's limit is used up")
    parts = _REASONS.split(answer, maxsplit=1)
    rewrite = parts[0].strip()
    if raw.get("is_error") or not fields(rewrite):
        raise KeelError("its answer could not be used")
    after = parts[1] if len(parts) > 1 else ""
    reasons = [line.strip().lstrip("-*• ").strip() for line in after.splitlines()]
    return rewrite, [reason for reason in reasons if reason]


def review(
    ws: Workspace,
    project: str,
    draft: str,
    flow: str,
    run: crew.Runner | None = None,
) -> dict[str, Any]:
    """Mark the draft and, only when something is missing, have it rewritten. Saved, never sent."""
    check_project(ws, project)
    known = facts(ws, project, draft, flow)
    before = score(draft, known)
    rewrite, error = draft, ""
    reasons: list[str] = []
    try:
        if gaps := missing(before):
            asked = _asked(ws, draft, known, gaps)
            rewrite, reasons = _rewrite(ws, asked, run or crew.run_claude)
        rewrite = _finish(rewrite, draft, known, before)
    except subprocess.TimeoutExpired:
        error = f"The coach took more than {SECONDS} seconds."
    except (KeelError, OSError, ValueError, AttributeError) as failed:
        error = f"The coach could not help: {str(failed)[:200]}."
    items = before
    if not error:
        filled = {item["name"] for item in before if item["state"] == "filled"}
        items = score(rewrite, known)
        for item in items:
            if item["state"] != "missing":
                item["state"] = "filled" if item["name"] in filled else "said"
    else:
        rewrite = draft
    number = secrets.token_hex(8)
    scrub = Scrubber(ws)
    _keep(
        ws.root,
        {
            "kind": "review",
            "id": number,
            "project": project,
            "flow": flow,
            "draft": scrub.text(draft),
            "rewrite": scrub.text(rewrite),
            "missing": missing(before),
        },
    )
    return {
        "id": number,
        "items": items,
        "rewrite": rewrite,
        "reasons": reasons,
        "trend": trend(ws.root),
        "error": error,
    }


# -- what is kept ----------------------------------------------------------------------------------------------------


def path(root: Path) -> Path:
    return root / "crew" / "coach.jsonl"


def _keep(root: Path, row: dict[str, Any]) -> None:
    at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    crew._append(path(root), {"at": at, **row})


def _rows(root: Path, kind: str) -> list[dict[str, Any]]:
    return [row for row in crew._rows(path(root)) if row.get("kind") == kind]


def _unanswered(text: str) -> str:
    """Without the lines left at `?`, which say nothing to an agent."""
    for name, value in fields(text).items():
        if value.strip() == "?":
            text = _set(text, name, None)
    return text.strip()


def take(ws: Workspace, number: str, project: str, text: str) -> str:
    """The text to start a job with, for a review that is real, for this project and not used yet."""
    found = next((r for r in _rows(ws.root, "review") if r.get("id") == number), None)
    if found is None:
        raise ValidationError(
            "a new job needs a review of its prompt, or the coach switched off: review it first"
        )
    if found.get("project") != project:
        raise ValidationError("that review was for another project: review the prompt again")
    if any(r.get("review") == number for r in _rows(ws.root, "sent")):
        raise ConflictError("this review was sent already")
    if not (kept := _unanswered(text)):
        raise ValidationError("prompt is needed")
    return kept


def gaps(ws: Workspace, project: str, text: str, flow: str) -> list[str]:
    """What a prompt leaves out. Read it before the job is made: a backlog item it names is then a job itself."""
    return missing(score(text, facts(ws, project, text, flow)))


def sent(
    ws: Workspace,
    number: str,
    project: str,
    flow: str,
    text: str,
    task: str,
    left_out: list[str] | None = None,
) -> None:
    """Keep what became a job. With the coach off `number` is empty and `left_out` is what `gaps` said."""
    found = next((r for r in _rows(ws.root, "review") if r.get("id") == number), None)
    _keep(
        ws.root,
        {
            "kind": "sent",
            "review": number,
            "job": task,
            "project": project,
            "flow": flow,
            "sent": Scrubber(ws).text(text),
            "draft_missing": found["missing"] if found else left_out or [],
        },
    )


def _edits(root: Path) -> list[tuple[str, str]]:
    """The owner's last changes to a rewrite, which show the coach their wording."""
    rewrites = {r["id"]: r["rewrite"] for r in _rows(root, "review")}
    found = []
    for row in _rows(root, "sent"):
        was = rewrites.get(row.get("review"))
        if was is not None and _unanswered(was) != row["sent"]:
            found.append((was, row["sent"]))
    return found[-EXAMPLES:]


def _mean(numbers: list[float]) -> float:
    return round(sum(numbers) / len(numbers), 2)


def trend(root: Path) -> dict[str, float | None]:
    """Missing items per prompt: the last ten sent, and the ten before."""
    gaps = [float(len(r.get("draft_missing", []))) for r in _rows(root, "sent")]
    last, before = gaps[-TREND:], gaps[-2 * TREND : -TREND]
    return {"last": _mean(last) if last else None, "before": _mean(before) if before else None}


# -- the report ------------------------------------------------------------------------------------------------------


def _reverts(folder: Path, base: str, last: str) -> int:
    """Reverts of the job's commits, made with `git revert`."""
    if not base or not last:
        return 0
    theirs = set(crew._git(folder, "rev-list", f"{base}..{last}").split())
    later = crew._git(folder, "log", "--format=%B", f"{last}..HEAD")
    return sum(
        1 for full in re.findall(r"This reverts commit ([0-9a-f]{40})", later) if full in theirs
    )


def report(ws: Workspace) -> list[dict[str, Any]]:
    """By month: how much prompts left out, how much each job had to be redone, and what it cost."""
    months: dict[str, list[dict[str, Any]]] = {}
    for row in _rows(ws.root, "sent"):
        months.setdefault(str(row.get("at", ""))[:7], []).append(row)
    state, paths = crew.load_state(ws.root), project_paths(ws)
    found = []
    for month, rows in sorted(months.items()):
        jobs = {r["job"]: r.get("project", "") for r in rows if r.get("job")}
        sendbacks, followups, reverts, costs = [], [], [], []
        for job, project in jobs.items():
            entry, turns = state.get(job, {}), crew.turns(ws.root, job)
            sendbacks.append(float(sum(t.get("outcome") == "back" for t in turns)))
            followups.append(float(entry.get("followups", 0)))
            costs.append(float(entry.get("total_cost") or sum(t.get("cost", 0) for t in turns)))
            reverted = 0
            if project in paths:
                base, last = str(entry.get("base", "")), str(entry.get("last_commit", ""))
                reverted = _reverts(project_dir(ws) / paths[project], base, last)
            reverts.append(float(reverted))
        found.append(
            {
                "month": month,
                "prompts": len(rows),
                "missing": _mean([float(len(r.get("draft_missing", []))) for r in rows]),
                "jobs": len(jobs),
                "sendbacks": _mean(sendbacks or [0.0]),
                "followups": _mean(followups or [0.0]),
                "reverts": _mean(reverts or [0.0]),
                "cost": _mean(costs or [0.0]),
            }
        )
    return found
