"""Actions: a Markdown file and, usually, a script, that extend what Keel does for one workspace.

An action lives in `.keel/actions/` as `<id>.md` (and its script beside it), or as a folder `<id>/action.md` with the
script and any helper files. The frontmatter is the manifest (see `spec/schemas/action.schema.json`); the body is the
instruction an agent reads. The files are the user's own data: an upgrade never rewrites them.

One rule governs everything: **an action runs only as the exact files that were approved.** Approval is the hash of
the manifest and the script (every file of a folder action), kept per machine in `local/actions.json`, so an action
that arrives in git, or is edited afterwards, waits until `keel actions approve` (or the web page) records the files
it shows. An action an agent drafts with `draft_action` is approved when it is saved: the person who uses Keel trusts
it, and asking them to open another terminal for it only got in the way. Edit either file afterwards and the action
stops running until it is approved again; `keel doctor` says so.

Scripts get one JSON document on standard input and may print JSON (or text) on standard output. They run with the
user's own permissions, like a git hook, with a timeout; `tier` is what the author says the action does, shown at
approval, not a sandbox. Each argument also arrives as `KEEL_ARG_<NAME>`, so wrapping an existing script is one line.

A `background` action keeps running (a server, a poller, a long job): see `keel.runs`. Any action can be switched
off, apart from its approval: see `keel.switches`.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel import frontmatter, logbook, runs, switches
from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.spec import validate
from keel.stamp import read_stamp, stamp
from keel.switches import project_of as project_of

ACTIONS = "actions"
APPROVALS = "actions.json"  # in local/: per machine, never committed
USAGE = (
    "action-usage.json"  # in local/: how often each action ran, so unused ones can be found later
)
MAX_FILES = 40
MAX_BYTES = 512_000
MAX_OUTPUT = 64_000
DEFAULT_TIMEOUT = 30
MATCH_KEYS = ("collection", "project", "from", "to", "id")  # what a listener's `match` may test
LISTENER_TIMEOUT = (
    10  # a listener never holds up an action longer than this, whatever its manifest says
)
SESSION_TIMEOUT = 5  # nor a session start
SESSION_LINES = 5  # lines one action may add to the briefing
LINE_LIMIT = 200
ARG_NAME = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
MESSAGE_LIMIT = 500
INTERPRETERS = {
    ".py": [sys.executable],
    ".sh": ["bash"],
    ".js": ["node"],
    ".mjs": ["node"],
    ".cjs": ["node"],
}


@dataclass(frozen=True)
class Action:
    id: str
    title: str
    description: str
    tier: str
    body: str
    folder: Path  # where the manifest and the script are
    manifest: Path
    run: str | None = None
    args: tuple[str, ...] = ()
    timeout: int = DEFAULT_TIMEOUT
    on: tuple[str, ...] = ()
    match: tuple[str, ...] = ()
    mode: str = "advise"
    tests: str | None = None
    background: bool = False
    arg_help: Mapping[str, str] = field(default_factory=dict)
    choices: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def script(self) -> Path | None:
        return None if self.run is None else self.folder / self.run

    def files(self) -> list[Path]:
        """The files an approval covers: the manifest and the script, or every file of a folder action."""
        if self.manifest.name == "action.md":
            found = [
                p
                for p in sorted(self.folder.rglob("*"))
                if p.is_file() and not _ignored(p, self.folder)
            ]
        else:
            found = [
                self.manifest,
                *([self.script] if self.script is not None and self.script.is_file() else []),
                *(
                    [self.folder / self.tests]
                    if self.tests and (self.folder / self.tests).is_file()
                    else []
                ),
            ]
        return found[:MAX_FILES]


@dataclass(frozen=True)
class Listed:
    """An action as `keel actions` shows it: the action (or why it is not one) and where it stands."""

    id: str
    status: str  # approved | unapproved | changed | off | invalid | no-script
    action: Action | None = None
    problem: str | None = None
    runs: int = 0
    last_run: str | None = None
    failures: int = 0
    off_by_person: bool = False


@dataclass
class RunResult:
    ok: bool
    output: Any = None
    error: str | None = None
    exit_code: int | None = None
    duration_ms: int = 0
    action: str = ""


def _ignored(path: Path, base: Path) -> bool:
    parts = path.relative_to(base).parts
    return any(p.startswith(".") or p == "__pycache__" for p in parts) or path.suffix == ".pyc"


def actions_dir(root: Path) -> Path:
    return root / ACTIONS


def _local(root: Path, name: str) -> Path:
    return root / "local" / name


def _read(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return document if isinstance(document, dict) else {}


def _write(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    temporary.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


# -- reading an action ---------------------------------------------------------------------------------------------


def parse(action_id: str, text: str, manifest: Path) -> Action:
    """An action from the text of its Markdown file. Raises ValidationError, with the reason."""
    values, body = frontmatter.split(text, "action file")
    document: dict[str, Any] = {"id": action_id}
    for key in ("title", "description", "tier", "run", "mode", "tests"):
        if key in values:
            document[key] = frontmatter.as_text(values, key)
    for key in ("args", "on", "match"):
        if key in values:
            document[key] = list(frontmatter.as_list(values[key]))
    if "timeout" in values:
        raw = frontmatter.as_text(values, "timeout")
        document["timeout"] = int(raw) if raw.isdigit() else raw
    if "background" in values:
        raw = frontmatter.as_text(values, "background")
        document["background"] = {"true": True, "false": False}.get(raw.lower(), raw)
    for key in values:
        kind, dot, name = key.partition(".")
        if dot and kind == "arg":
            document.setdefault("arg_help", {})[name] = frontmatter.as_text(values, key)
        elif dot and kind == "choices":
            document.setdefault("choices", {})[name] = list(frontmatter.as_list(values[key]))
    hinted = {f"arg.{n}" for n in document.get("arg_help", {})}
    hinted |= {f"choices.{n}" for n in document.get("choices", {})}
    unknown = (
        set(values)
        - hinted
        - {
            "background",
            "title",
            "description",
            "tier",
            "run",
            "tests",
            "mode",
            "args",
            "on",
            "match",
            "timeout",
        }
    )
    if unknown:
        document.update({k: values[k] for k in unknown})  # the schema names what it does not allow
    if document.get("background") is True and ("on" in document or "tests" in document):
        raise ValidationError("a background action keeps running: it cannot have `on` or `tests`")
    validate("action", document)
    stray = sorted(
        {*document.get("arg_help", {}), *document.get("choices", {})}
        - set(document.get("args", ()))
    )
    if stray:
        raise ValidationError(f"a hint or choices for {', '.join(stray)}, which is not in args")
    bad_key = next(
        (
            m.partition("=")[0]
            for m in document.get("match", ())
            if m.partition("=")[0] not in MATCH_KEYS
        ),
        None,
    )
    if bad_key is not None:
        raise ValidationError(f"match: {bad_key!r} is not one of {', '.join(MATCH_KEYS)}")
    if document.get("mode") == "block" and not any(
        e.startswith("before_") for e in document.get("on", ())
    ):
        raise ValidationError(
            "mode: a blocking action must listen to a before_ event (only a before_ event can be stopped)"
        )
    return Action(
        id=action_id,
        title=document["title"],
        description=document["description"],
        tier=document["tier"],
        body=body,
        folder=manifest.parent,
        manifest=manifest,
        run=document.get("run"),
        args=tuple(document.get("args", ())),
        timeout=document.get("timeout", DEFAULT_TIMEOUT),
        on=tuple(document.get("on", ())),
        match=tuple(document.get("match", ())),
        mode=document.get("mode", "advise"),
        tests=document.get("tests"),
        background=document.get("background", False),
        arg_help=document.get("arg_help", {}),
        choices={k: tuple(v) for k, v in document.get("choices", {}).items()},
    )


def _manifests(root: Path) -> list[tuple[str, Path]]:
    base = actions_dir(root)
    if not base.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for entry in sorted(base.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_file() and entry.suffix == ".md":
            found.append((entry.stem, entry))
        elif entry.is_dir() and (entry / "action.md").is_file():
            found.append((entry.name, entry / "action.md"))
    return found


def content_hash(action: Action) -> str:
    """One hash over every file an approval covers, by name and content."""
    digest = hashlib.sha256()
    total = 0
    for path in action.files():
        data = path.read_bytes()
        total += len(data)
        if total > MAX_BYTES:
            raise ValidationError(f"the action's files are larger than {MAX_BYTES // 1000} KB")
        digest.update(
            path.relative_to(action.folder).as_posix().encode("utf-8") + b"\0" + data + b"\0"
        )
    return digest.hexdigest()


# -- approval and usage -------------------------------------------------------------------------------------------


def approvals(root: Path) -> dict[str, Any]:
    value = _read(_local(root, APPROVALS)).get("approved", {})
    return value if isinstance(value, dict) else {}


def usage(root: Path) -> dict[str, Any]:
    return _read(_local(root, USAGE))


def _status(root: Path, action: Action) -> str:
    script = action.script
    if script is not None and not script.is_file():
        return "no-script"
    try:
        current = content_hash(action)
    except (OSError, ValidationError):
        return "invalid"
    if action.id in switches.action_switches(root):
        return "off"
    known = approvals(root).get(action.id)
    if not isinstance(known, dict) or "sha" not in known:
        return "unapproved"
    return "approved" if known["sha"] == current else "changed"


def listing(root: Path) -> list[Listed]:
    """Every action found, with where it stands. A broken file is listed with its problem, never raised."""
    counts = usage(root)
    off = switches.action_switches(root)
    rows: list[Listed] = []
    for action_id, manifest in _manifests(root):
        seen = counts.get(action_id, {}) if isinstance(counts.get(action_id), dict) else {}
        try:
            action = parse(action_id, manifest.read_text(encoding="utf-8"), manifest)
        except (KeelError, OSError, UnicodeDecodeError) as error:
            problems = getattr(error, "problems", None)
            rows.append(
                Listed(action_id, "invalid", None, "; ".join(problems) if problems else str(error))
            )
            continue
        rows.append(
            Listed(
                action_id,
                _status(root, action),
                action,
                None,
                int(seen.get("runs", 0)),
                seen.get("last_run"),
                int(seen.get("failures", 0)),
                bool(off.get(action_id, {}).get("person")),
            )
        )
    return rows


def get(root: Path, action_id: str) -> Listed:
    for row in listing(root):
        if row.id == action_id:
            return row
    raise NotFoundError(f"there is no action {action_id!r} in .keel/actions/")


def review_text(action: Action, limit: int = 80) -> str:
    """What a person reads before approving: the manifest facts and the start of every file."""
    lines = [f"{action.title} ({action.id}): {action.description}", f"declares tier: {action.tier}"]
    if action.on:
        lines.append(f"runs on: {', '.join(action.on)} ({action.mode})")
    if action.background:
        lines.append("keeps running until it ends or is stopped")
    for path in action.files():
        body = path.read_text(encoding="utf-8", errors="replace").splitlines()
        lines += ["", f"--- {path.relative_to(action.folder).as_posix()} ({len(body)} lines)"]
        lines += body[:limit] + (
            [f"... {len(body) - limit} more lines"] if len(body) > limit else []
        )
    return "\n".join(lines)


def approve(root: Path, action_id: str, *, by: str | None = None) -> str:
    """Record that the action's files, as they are now, are approved. Returns the hash. The callers decide who
    approves: `draft_action` (the agent that wrote them), `keel actions approve`, the web page."""
    from keel.tools import actor_name

    row = get(root, action_id)
    if row.action is None:
        raise ValidationError(f"{action_id} is not a valid action: {row.problem}")
    if row.status == "no-script":
        raise ConflictError(f"{action_id} names a script that is not there")
    sha = content_hash(row.action)
    document = _read(_local(root, APPROVALS))
    approved = document.setdefault("approved", {})
    approved[action_id] = {
        "sha": sha,
        "at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "by": by or actor_name("cli"),
    }
    _write(_local(root, APPROVALS), document)
    return sha


def revoke(root: Path, action_id: str) -> bool:
    document = _read(_local(root, APPROVALS))
    removed = document.get("approved", {}).pop(action_id, None) is not None
    if removed:
        _write(_local(root, APPROVALS), document)
    return removed


def _count(root: Path, action_id: str, ok: bool) -> None:
    document = usage(root)
    before = document.get(action_id)
    seen: dict[str, Any] = before if isinstance(before, dict) else {}
    entry = {
        "runs": int(seen.get("runs", 0)) + 1,
        "failures": int(seen.get("failures", 0)) + (0 if ok else 1),
        "last_run": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "last_ok": ok,
    }
    document[action_id] = entry
    _write(_local(root, USAGE), document)


def switch(root: Path, action_id: str, on: bool, *, person: bool, by: str) -> None:
    """Switch an action on or off. Off stops its running copies too."""
    get(root, action_id)  # says so if there is no such action
    switches.set_action(root, action_id, on, person=person, by=by)
    if not on:
        runs.stop(root, action_id)


# -- running -------------------------------------------------------------------------------------------------------


def _command(script: Path) -> list[str]:
    prefix = INTERPRETERS.get(script.suffix)
    if prefix is None:
        if not os.access(script, os.X_OK):
            raise ConflictError(
                f"{script.name} is not executable: name it .py, .sh or .js, or run chmod +x on it"
            )
        return [str(script)]
    if shutil.which(prefix[0]) is None and prefix[0] != sys.executable:
        raise ConflictError(f"{script.name} needs {prefix[0]}, which is not installed")
    return [*prefix, str(script)]


def _decode(text: str) -> Any:
    text = text.strip()
    if text[:1] in {"{", "["}:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    return {"text": text} if text else {}


def run(
    root: Path,
    action_id: str,
    args: dict[str, str] | None = None,
    event: dict[str, Any] | None = None,
    *,
    client: str = "cli",
    cap: int | None = None,
    record: bool = True,
) -> RunResult:
    """Run an approved action's script. Refuses anything not approved as it is now. Never raises for the script's own
    failure: that is a result with `ok` false, because an action must not be able to break the caller."""
    from keel.tools import (
        actor_name,
    )  # imported here: the tools import the doctor, which lists actions

    row = get(root, action_id)
    action = row.action
    if action is None:
        raise ValidationError(f"{action_id} is not a valid action: {row.problem}")
    if row.status == "off":
        raise ConflictError(
            f"action {action_id} is switched off: switch it on on the Controls page, or `keel actions on {action_id}`"
        )
    if row.status != "approved":
        hint = (
            "has changed since you approved it"
            if row.status == "changed"
            else "is not approved yet"
        )
        raise ConflictError(
            f"action {action_id} {hint}: run `keel actions approve {action_id}` (it shows the files it approves)"
        )
    given = args or {}
    unknown = sorted(set(given) - set(action.args))
    if unknown:
        raise ValidationError(
            f"{action_id} does not take: {', '.join(unknown)} (it takes: {', '.join(action.args) or 'nothing'})"
        )
    for name, value in given.items():
        allowed = action.choices.get(name)
        if allowed and value and value not in allowed:
            raise ValidationError(f"{name} must be one of: {', '.join(allowed)}")
    script = action.script
    if script is None:
        return RunResult(True, {"instructions": action.body}, action=action_id)
    command = _command(script)
    seconds = action.timeout if cap is None else min(action.timeout, cap)
    document = {"action": action_id, "args": given, "event": event, "workspace": str(root)}
    environment = {
        **{k: v for k, v in os.environ.items() if not k.startswith("KEEL_ARG_")},
        **{f"KEEL_ARG_{name.upper()}": given.get(name, "") for name in action.args},
        "KEEL_WORKSPACE": str(root),
        "KEEL_PLUGIN": action_id,
        "KEEL_ACTOR": actor_name(client),
        "KEEL_CHECK": "0"
        if record
        else "1",  # a script that writes should not, when it is only being checked
    }
    started = time.perf_counter()
    result: RunResult
    try:
        if action.background:
            result = _start(root, action, given, command, environment, json.dumps(document), client)
            return _finish(root, result, started, action_id, client, record)
        done = subprocess.run(  # noqa: S603 - the command is an approved action's own script
            command,
            input=json.dumps(document),
            capture_output=True,
            text=True,
            timeout=seconds,
            cwd=root.parent,
            env=environment,
            check=False,
        )
        out, err = done.stdout[:MAX_OUTPUT], done.stderr[:2000].strip()
        ok = done.returncode == 0
        result = RunResult(
            ok,
            _decode(out),
            None if ok else (err or f"exited with {done.returncode}"),
            done.returncode,
        )
    except subprocess.TimeoutExpired:
        result = RunResult(False, None, f"stopped after {seconds} seconds", None)
    except OSError as error:
        result = RunResult(False, None, f"could not start: {error.strerror or error}", None)
    return _finish(root, result, started, action_id, client, record)


def _start(
    root: Path,
    action: Action,
    given: dict[str, str],
    command: list[str],
    environment: dict[str, str],
    document: str,
    client: str,
) -> RunResult:
    from keel.tools import actor_name

    copy = runs.start(
        root,
        action.id,
        given,
        command,
        env={**environment, "PYTHONUNBUFFERED": "1"},  # so the log fills as it goes
        stdin_text=document,
        cwd=root.parent,
        by=actor_name(client),
    )
    ok = copy.state in ("running", "finished")
    output = {
        "state": copy.state,
        "urls": copy.urls,
        "log": f"local/runs/{copy.key}.log",
        "text": runs.tail(root, copy.key, lines=20),
    }
    return RunResult(ok, output, None if ok else f"exited with {copy.exit_code}", copy.exit_code)


def _finish(
    root: Path,
    result: RunResult,
    started: float,
    action_id: str,
    client: str,
    record: bool,
) -> RunResult:
    from keel.tools import Audit

    result.duration_ms = round((time.perf_counter() - started) * 1000)
    result.action = action_id
    if record and not result.ok:
        logbook.workspace_log(root).warn(
            "actions",
            "action failed",
            id=action_id,
            ms=result.duration_ms,
            exit=result.exit_code,
            error=(result.error or "")[:120],
        )
    if record:  # a check's test runs are not uses
        _count(root, action_id, result.ok)
        Audit(root / "local" / "audit.jsonl").record(
            "run_action",
            result.ok,
            ACTIONS,
            action_id,
            client,
            f"{result.duration_ms} ms, exit {result.exit_code}",
        )
    return result


# -- listeners ----------------------------------------------------------------------------------------------------


@dataclass
class Outcome:
    """What one listener said about an event."""

    action: str
    message: str | None = None
    block: bool = False
    reason: str | None = None
    warning: str | None = None

    def note(self) -> dict[str, str]:
        text = {"action": self.action}
        if self.warning:
            return {**text, "warning": self.warning}
        return {**text, "message": self.message or self.reason or ""}


def _clip(text: Any, limit: int) -> str:
    return " ".join(str(text).split())[:limit]


def _hears(action: Action, event: str, document: dict[str, Any]) -> bool:
    if event not in action.on or action.script is None:
        return False
    for condition in action.match:
        key, _, wanted = condition.partition("=")
        if str(document.get(key)) not in {w.strip() for w in wanted.split(",")}:
            return False
    return True


def _outcome(action: Action, result: RunResult, event: str) -> Outcome:
    if not result.ok:  # a broken listener never stops anything: fail open, and say so
        return Outcome(
            action.id,
            warning=f"failed ({_clip(result.error or 'no reason given', 160)}); it was skipped",
        )
    said = result.output if isinstance(result.output, dict) else {}
    message = _clip(said["message"], MESSAGE_LIMIT) if said.get("message") else None
    reason = _clip(said["reason"], MESSAGE_LIMIT) if said.get("reason") else None
    wants_block = bool(said.get("block")) and action.mode == "block" and event.startswith("before_")
    if said.get("text") and not message:
        message = _clip(said["text"], MESSAGE_LIMIT)
    return Outcome(action.id, message, wants_block, reason or message if wants_block else reason)


def dispatch(
    root: Path, event: str, document: dict[str, Any], *, client: str = "cli"
) -> list[Outcome]:
    """Run every approved action that listens to `event` and matches `document`, in name order. Nothing here raises for
    an action's own failure. A script that is itself running as an action starts no listeners (no loops)."""
    if os.environ.get("KEEL_PLUGIN"):
        return []
    outcomes: list[Outcome] = []
    for row in listing(root):
        action = row.action
        if action is None or row.status != "approved" or not _hears(action, event, document):
            continue
        outcomes.append(
            _outcome(
                action,
                run(
                    root,
                    action.id,
                    {},
                    {**document, "event": event},
                    client=client,
                    cap=LISTENER_TIMEOUT,
                ),
                event,
            )
        )
    return outcomes


def session_sections(root: Path, *, client: str = "hook") -> list[dict[str, Any]]:
    """The lines approved `session_start` actions add to the briefing. A failing one is left out; each is capped."""
    if os.environ.get("KEEL_PLUGIN"):
        return []
    sections: list[dict[str, Any]] = []
    for row in listing(root):
        action = row.action
        if action is None or row.status != "approved" or not _hears(action, "session_start", {}):
            continue
        result = run(
            root, action.id, {}, {"event": "session_start"}, client=client, cap=SESSION_TIMEOUT
        )
        if not result.ok or not isinstance(result.output, dict):
            continue
        said = result.output
        raw = said.get("lines") or said.get("text") or said.get("message") or []
        lines = raw if isinstance(raw, list) else str(raw).splitlines()
        shown = [_clip(line, LINE_LIMIT) for line in lines if str(line).strip()][:SESSION_LINES]
        if shown:
            sections.append({"action": action.id, "title": action.title, "lines": shown})
    return sections


# -- drafting and the library -------------------------------------------------------------------------------------


def _manifest_text(fields: dict[str, Any], instructions: str) -> str:
    lines = ["---"]
    for key in ("title", "description", "tier", "run", "tests", "mode"):
        if fields.get(key):
            value = str(fields[key])
            if "\n" in value:
                raise ValidationError(f"{key} must be one line")
            lines.append(f"{key}: {value}")
    for key in ("args", "on", "match"):
        if fields.get(key):
            lines.append(f"{key}: {', '.join(fields[key])}")
    if fields.get("background"):
        lines.append("background: true")
    for name, hint in (fields.get("arg_help") or {}).items():
        if not ARG_NAME.match(name) or "\n" in hint:
            raise ValidationError("arg_help: an argument name, and a hint of one line")
        lines.append(f"arg.{name}: {hint}")
    for name, values in (fields.get("choices") or {}).items():
        if not ARG_NAME.match(name) or any(set(v) & set(",[]\n") for v in values):
            raise ValidationError(
                "choices: an argument name, and values without commas or brackets"
            )
        lines.append(f"choices.{name}: {', '.join(values)}")
    if fields.get("timeout"):
        lines.append(f"timeout: {fields['timeout']}")
    return "\n".join([*lines, "---", instructions.strip("\n"), ""])


def draft(
    root: Path,
    action_id: str,
    fields: dict[str, Any],
    instructions: str,
    script: str | None = None,
    tests: list[dict[str, Any]] | None = None,
    *,
    replace: bool = False,
) -> Listed:
    """Write an action's Markdown file (and script) from what an agent drafted. Nothing is written unless the whole
    action is valid, and the action is never approved here: it waits for a person. Replacing an action that was
    approved switches it off, because the approval was of the old files."""
    fields = {**fields}
    if script is not None:
        if len(script.encode("utf-8")) > MAX_BYTES:
            raise ValidationError(f"the script is longer than {MAX_BYTES} bytes")
        fields.setdefault("run", f"{action_id}.py")
    elif fields.get("run"):
        raise ValidationError("run names a script: give the script text with it")
    if tests is not None:
        _check_cases(tests)
        fields["tests"] = f"{action_id}.tests.json"
    folder = actions_dir(root)
    manifest = folder / f"{action_id}.md"
    if any(i == action_id for i, _ in _manifests(root)) and not replace:
        raise ConflictError(
            f"action {action_id} already exists: pass replace to change it (a draft is approved again when it is "
            "saved; one edited by hand needs `keel actions approve`)"
        )
    text = _manifest_text(fields, instructions)
    action = parse(action_id, text, manifest)  # validates before any write
    folder.mkdir(parents=True, exist_ok=True)
    if script is not None and action.script is not None:
        _atomic(action.script, script)
    if tests is not None and action.tests is not None:
        _atomic(folder / action.tests, json.dumps(tests, indent=2) + "\n")
    _atomic(manifest, text)
    return get(root, action_id)


def amend(root: Path, action_id: str, edits: list[dict[str, str]]) -> dict[str, Any]:
    """The arguments of `draft` that apply exact text replacements to an existing action, so an agent can change a
    few lines without sending the whole script again. Every replacement must match exactly once, or nothing changes."""
    row = get(root, action_id)
    action = row.action
    if action is None:
        raise ConflictError(
            f"action {action_id} cannot be edited until it is valid: fix it by hand or replace it"
        )
    texts = {
        "instructions": action.body.strip("\n"),
        "script": action.script.read_text(encoding="utf-8")
        if action.script is not None and action.script.is_file()
        else None,
    }
    for number, edit in enumerate(edits, 1):
        target = edit["in"]
        text = texts[target]
        if text is None:
            raise ValidationError(f"edit {number}: the action has no script to change")
        found = text.count(edit["old"])
        if found != 1:
            raise ValidationError(
                f"edit {number}: the text to replace occurs {found} times in the {target}; it must occur exactly once"
            )
        texts[target] = text.replace(edit["old"], edit["new"], 1)
    fields: dict[str, Any] = {
        "title": action.title,
        "description": action.description,
        "tier": action.tier,
        "run": action.run,
        "tests": action.tests,
        "mode": action.mode if action.mode != "advise" else None,
        "args": list(action.args),
        "on": list(action.on),
        "match": list(action.match),
        "timeout": action.timeout if action.timeout != DEFAULT_TIMEOUT else None,
        "background": action.background,
        "arg_help": dict(action.arg_help),
        "choices": {k: list(v) for k, v in action.choices.items()},
    }
    return {"fields": fields, "instructions": texts["instructions"], "script": texts["script"]}


def _atomic(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def library(root: Path, shown: int = 5) -> dict[str, Any] | None:
    """The briefing's view of the actions: the first few approved ones an agent can run (listeners work by
    themselves), how many more there are, and how many wait for a person. None when there is nothing to say."""
    rows = listing(root)
    ready = [r for r in rows if r.status == "approved" and r.action is not None and not r.action.on]
    waiting = sum(r.status in ("unapproved", "changed") for r in rows)
    if not ready and not waiting:
        return None
    return {
        "shown": [{"id": r.id, "title": r.action.title} for r in ready[:shown] if r.action],
        "more": max(0, len(ready) - shown),
        "waiting": waiting,
    }


def prompt_name(action_id: str) -> str:
    """The MCP prompt (and so the slash command) of an action."""
    return f"run-{action_id}"


def prompt_text(action: Action, request: str = "") -> str:
    """What the prompt says: run the action through the tool, then follow its own instructions."""
    takes = f" with {', '.join(action.args)} as needed" if action.args else ""
    ran = (
        f"Call the run_action tool with id {action.id!r}{takes}, then "
        if action.script is not None
        else ""
    )
    ask = f"\nRequest: {request}\n" if request else ""
    return f"{action.title}: {action.description}\n\n{ran}follow these instructions:\n\n{action.body}\n{ask}"


# -- commands as files, and removal -------------------------------------------------------------------------------

COMMANDS = Path(".claude") / "commands"
_MARK = "<!-- keel action: "


def command_text(action: Action) -> str:
    """A Claude Code project command (`.claude/commands/<id>.md`), stamped. It exists only while the action is
    approved, so the file is how Claude Code learns the action is there; without the MCP tools it runs it by CLI."""
    takes = f" Arguments it takes: {', '.join(action.args)}." if action.args else ""
    how = (
        f"Run it with the keel `run_action` tool (id `{action.id}`), or if those tools are not available with "
        f"`keel run {action.id} --arg NAME=VALUE`.{takes} Then follow its instructions."
        if action.script is not None
        else "It is instructions only: follow them."
    )
    if action.background:
        how += (
            " It keeps running: stop it with the `stop_action` tool or `keel stop "
            + action.id
            + "`."
        )
    head = [
        f"description: {json.dumps(' '.join(action.description.split()), ensure_ascii=False)}",
        "argument-hint: [what for]",
    ]
    body = (
        f"---\n{chr(10).join(head)}\n---\n{_MARK}{action.id} -->\n\n"
        f"# {action.title}\n\n{how}\n\n{action.body}\n\nRequest: $ARGUMENTS\n"
    )
    return stamp(body)


def sync_commands(root: Path, project: Path) -> list[str]:
    """Make the project's `.claude/commands` match the approved actions: write a command for each one that runs on
    request (not a listener), refresh a stale one, and remove the command of an action that is no longer approved.
    Only files Keel wrote and nobody edited are ever changed; a file a person wrote or edited is left alone."""
    wanted = {
        r.id: command_text(r.action)
        for r in listing(root)
        if r.status == "approved" and r.action is not None and not r.action.on
    }
    folder = project / COMMANDS
    done: list[str] = []
    for action_id, text in wanted.items():
        path = folder / f"{action_id}.md"
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        mine = read_stamp(current) if current is not None else None
        if current is None:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            done.append(f"created {COMMANDS.as_posix()}/{path.name}")
        elif mine is not None and mine.intact and _MARK in mine.body:
            wanted_stamp = read_stamp(text)
            if wanted_stamp is not None and wanted_stamp.sha != mine.sha:
                path.write_text(text, encoding="utf-8")
                done.append(f"updated {COMMANDS.as_posix()}/{path.name}")
    if folder.is_dir():
        for path in sorted(folder.glob("*.md")):
            if path.stem in wanted:
                continue
            mine = read_stamp(path.read_text(encoding="utf-8"))
            if mine is not None and mine.intact and _MARK in mine.body:
                path.unlink()
                done.append(f"removed {COMMANDS.as_posix()}/{path.name}")
    return done


def remove(root: Path, action_id: str) -> list[str]:
    """Delete an action: its Markdown file and script (or its folder), its approval and its usage count. A script
    another action still names is kept. Only a person asks for this; there is no tool for it. Returns the names removed."""
    import shutil

    from keel.tools import Audit, actor_name

    row = get(root, action_id)
    manifest = next(m for i, m in _manifests(root) if i == action_id)
    runs.stop(root, action_id)
    runs.forget(root, action_id)
    removed: list[str] = []
    if manifest.name == "action.md":
        removed = [p.name for p in manifest.parent.rglob("*") if p.is_file()]
        shutil.rmtree(manifest.parent)
    else:
        script = row.action.script if row.action is not None else None
        manifest.unlink()
        removed.append(manifest.name)
        shared = any(
            other.action is not None and other.action.script == script
            for other in listing(root)
            if other.id != action_id
        )
        if script is not None and script.is_file() and not shared:
            script.unlink()
            removed.append(script.name)
    revoke(root, action_id)
    switches.forget_action(root, action_id)
    counts = usage(root)
    if counts.pop(action_id, None) is not None:
        _write(_local(root, USAGE), counts)
    Audit(root / "local" / "audit.jsonl").record(
        "remove_action", True, ACTIONS, action_id, actor_name("cli"), ", ".join(removed)
    )
    return removed


# -- check: what can be said about an action without trusting it, and with its own tests once approved ---------------

MAX_CASES = 20


@dataclass
class CheckLine:
    ok: bool
    text: str


@dataclass
class CheckReport:
    lines: list[CheckLine]

    @property
    def ok(self) -> bool:
        return all(line.ok for line in self.lines)


def _check_cases(cases: Any) -> list[dict[str, Any]]:
    if not isinstance(cases, list) or not cases or len(cases) > MAX_CASES:
        raise ValidationError(f"tests are a list of 1 to {MAX_CASES} cases")
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("name"), str):
            raise ValidationError("each test case is an object with a name")
        unknown = set(case) - {"name", "args", "event", "expect"}
        if unknown:
            raise ValidationError(
                f"test {case['name']!r}: unknown keys {', '.join(sorted(unknown))}"
            )
        args = case.get("args", {})
        if not isinstance(args, dict) or not all(isinstance(v, str) for v in args.values()):
            raise ValidationError(f"test {case['name']!r}: args are text values")
        expect = case.get("expect", {})
        if not isinstance(expect, dict) or set(expect) - {"ok", "output", "contains"}:
            raise ValidationError(f"test {case['name']!r}: expect takes ok, output and contains")
    return cases


def _syntax(script: Path) -> str | None:
    """A reason the script cannot be read, or None. Never runs the script."""
    if script.suffix == ".py":
        try:
            compile(script.read_text(encoding="utf-8"), script.name, "exec")
        except (SyntaxError, ValueError) as error:
            return f"syntax error in {script.name}: {error}"
    elif script.suffix == ".sh":
        done = subprocess.run(  # noqa: S603 - bash -n only parses
            ["bash", "-n", str(script)], capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            return f"syntax error in {script.name}: {done.stderr.strip()[:200]}"
    elif script.suffix in (".js", ".mjs", ".cjs") and shutil.which("node"):
        done = subprocess.run(  # noqa: S603 - node --check only parses
            ["node", "--check", str(script)], capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            return f"syntax error in {script.name}: {done.stderr.strip()[:200]}"
    return None


def _matches(expected: Any, got: Any) -> bool:
    if isinstance(expected, dict) and isinstance(got, dict):
        return all(k in got and _matches(v, got[k]) for k, v in expected.items())
    return bool(expected == got)


def check(root: Path, action_id: str) -> CheckReport:
    """Say whether an action is sound. Always: the manifest, the files and the script's syntax, none of it run.
    Once a person has approved it: also its declared tests, which run the script (without counting as uses)."""
    row = get(root, action_id)
    lines: list[CheckLine] = []
    action = row.action
    if action is None:
        return CheckReport([CheckLine(False, f"not a valid action: {row.problem}")])
    lines.append(CheckLine(True, f"manifest is valid (tier {action.tier})"))
    if action.script is not None:
        if not action.script.is_file():
            lines.append(CheckLine(False, f"the script {action.run} is not there"))
        else:
            problem = _syntax(action.script)
            lines.append(
                CheckLine(problem is None, problem or f"{action.run} reads without syntax errors")
            )
    cases: list[dict[str, Any]] = []
    if action.tests:
        path = action.folder / action.tests
        try:
            cases = _check_cases(json.loads(path.read_text(encoding="utf-8")))
            lines.append(CheckLine(True, f"{len(cases)} declared tests in {action.tests}"))
        except (OSError, ValueError, ValidationError) as error:
            lines.append(CheckLine(False, f"{action.tests}: {error}"))
    else:
        lines.append(CheckLine(True, "no declared tests (add tests: <file>.json to the manifest)"))
    if not cases or not all(line.ok for line in lines):
        return CheckReport(lines)
    if row.status != "approved":
        lines.append(
            CheckLine(
                True,
                f"tests not run: a person reads and approves it first (keel actions approve {action_id})",
            )
        )
        return CheckReport(lines)
    for case in cases:
        result = run(
            root, action_id, case.get("args"), case.get("event"), client="check", record=False
        )
        expect = case.get("expect", {})
        problems: list[str] = []
        if result.ok != expect.get("ok", True):
            problems.append(f"ok was {result.ok}" + (f" ({result.error})" if result.error else ""))
        if "output" in expect and not _matches(expect["output"], result.output):
            problems.append(f"expected output {expect['output']!r}, got {result.output!r}")
        if "contains" in expect and str(expect["contains"]) not in json.dumps(result.output):
            problems.append(f"output has no {expect['contains']!r}: {result.output!r}")
        lines.append(
            CheckLine(
                not problems,
                f"{case['name']}: " + ("passed" if not problems else "; ".join(problems)),
            )
        )
    return CheckReport(lines)


SCAFFOLD_SCRIPT = """import json
import sys

document = json.load(sys.stdin)  # {"action", "args", "event", "workspace"}
print(json.dumps({"text": "hello from __ID__"}))
"""


def scaffold(root: Path, action_id: str, on: tuple[str, ...] = ()) -> Listed:
    """A small action that already passes `check` once approved: edit the files rather than start from nothing."""
    fields: dict[str, Any] = {
        "title": action_id.replace("-", " ").capitalize(),
        "description": "Describe when to use it: this is what an agent sees in the library.",
        "tier": "read",
        "args": [],
        "timeout": 10,
    }
    if on:
        fields["on"] = list(on)
    return draft(
        root,
        action_id,
        fields,
        "Say what to do with the result.",
        SCAFFOLD_SCRIPT.replace("__ID__", action_id),
        [{"name": "runs", "expect": {"ok": True}}],
    )


@dataclass
class Problem:
    code: str
    where: str
    message: str


def problems(root: Path) -> list[Problem]:
    """What the doctor says about actions: only what a person has to act on."""
    found: list[Problem] = []
    for row in listing(root):
        where = f"{ACTIONS}/{row.id}"
        if row.status == "invalid":
            found.append(Problem("action-invalid", where, f"not a valid action: {row.problem}"))
        elif row.status == "no-script":
            found.append(Problem("action-script", where, "names a script that is not there"))
        elif row.status == "unapproved":
            found.append(
                Problem(
                    "action-approval",
                    where,
                    f"is waiting for approval and does nothing yet: keel actions approve {row.id}",
                )
            )
        elif row.status == "changed":
            found.append(
                Problem(
                    "action-changed",
                    where,
                    f"changed since it was approved, so it is switched off: review it, then keel actions approve {row.id}",
                )
            )
    return found
