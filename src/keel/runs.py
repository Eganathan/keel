"""Actions that keep running: a local server, a poller, a long job.

Each running copy is kept in `local/runs/`: what was started (`<key>.json`), its output (`<key>.log`), how it ended
(`<key>.exit`) and a lock file that the whole process tree holds open while it lives (`<key>.lock`). The lock, not the
process number, says whether it is running, so a number the system has since given to something else is never
signalled. One copy per action and set of arguments. Needs macOS or Linux."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel.errors import ConflictError, NotFoundError

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

LOG_READ = 16_000  # characters of a log ever read into a result or a page
MAX_URLS = 8
START_WAIT = (
    2.0  # how long a start waits to see it fail: many print their address before they are up
)
_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}(~[0-9a-f]{8})?$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_URL = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\])(?::\d{1,5})?(?![\w@-]|\.\w)"
    r"(?:/[^\s\"'<>()\[\]]*)?"
)


@dataclass(frozen=True)
class Run:
    key: str
    action: str
    args: dict[str, str]
    state: str  # running | finished | failed | stopped | ended (no record of how: the machine restarted, say)
    started: str
    ended: str | None
    exit_code: int | None
    by: str
    urls: list[str]


def _folder(root: Path) -> Path:
    return root / "local" / "runs"


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _given(args: Mapping[str, str] | None) -> dict[str, str]:
    return {k: v for k, v in sorted((args or {}).items()) if v != ""}


def key_for(action_id: str, args: Mapping[str, str] | None) -> str:
    given = _given(args)
    if not given:
        return action_id
    return f"{action_id}~{hashlib.sha256(json.dumps(given).encode()).hexdigest()[:8]}"


def _read(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _write(path: Path, document: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    temporary.write_text(json.dumps(document) + "\n", encoding="utf-8")
    temporary.replace(path)


def _alive(lock: Path) -> bool:
    if fcntl is None:  # pragma: no cover
        return False
    try:
        handle = os.open(lock, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(handle)
    return False


def _claim(lock: Path) -> int | None:
    """The lock's file descriptor, held, or None when a copy is running."""
    handle = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    for _ in range(10):  # someone only asking "is it running?" holds it for an instant
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            time.sleep(0.02)
    os.close(handle)
    return None


def local_urls(text: str) -> list[str]:
    """The addresses on this machine that a script printed, for an Open button. Nothing else is ever linked."""
    found: list[str] = []
    for match in _URL.finditer(_ANSI.sub("", text)):
        url = match.group().rstrip(".,;:").replace("//0.0.0.0", "//localhost")
        if url not in found:
            found.append(url)
    return found[:MAX_URLS]


def _head(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            return handle.read(LOG_READ).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _run(base: Path, key: str) -> Run | None:
    record = _read(base / f"{key}.json")
    if not record:
        return None
    ending = _read(base / f"{key}.exit")
    code = ending.get("exit_code")
    if _alive(base / f"{key}.lock"):
        state = "running"
    elif record.get("stopped"):
        state = "stopped"
    elif code is not None:
        state = "finished" if code == 0 else "failed"
    else:
        state = "ended"
    return Run(
        key=key,
        action=str(record.get("action", "")),
        args=dict(record.get("args", {})),
        state=state,
        started=str(record.get("started", "")),
        ended=None if state == "running" else (record.get("stopped") or ending.get("ended")),
        exit_code=None if state == "running" else code,
        by=str(record.get("by", "")),
        urls=local_urls(_head(base / f"{key}.log")),
    )


def listing(root: Path) -> list[Run]:
    base = _folder(root)
    if not base.is_dir():
        return []
    keys = sorted(p.stem for p in base.glob("*.json") if _KEY.match(p.stem))
    return [run for key in keys if (run := _run(base, key)) is not None]


def one(root: Path, key: str) -> Run:
    run = _run(_folder(root), key) if _KEY.match(key) else None
    if run is None:
        raise NotFoundError("there is no such run")
    return run


def start(
    root: Path,
    action_id: str,
    args: Mapping[str, str],
    command: Sequence[str],
    *,
    env: Mapping[str, str],
    stdin_text: str,
    cwd: Path,
    by: str,
) -> Run:
    """Start a copy and return once it has ended or had a moment to fail."""
    if fcntl is None:  # pragma: no cover
        raise ConflictError("an action that keeps running needs macOS or Linux")
    base = _folder(root)
    base.mkdir(parents=True, exist_ok=True)
    given = _given(args)
    key = key_for(action_id, given)
    lock = _claim(base / f"{key}.lock")
    if lock is None:
        with_args = " ".join(f"{k}={v}" for k, v in given.items())
        raise ConflictError(
            f"{action_id} {with_args}".strip() + " is already running: stop it first"
        )
    try:
        (base / f"{key}.exit").unlink(missing_ok=True)
        (base / f"{key}.in").write_text(stdin_text, encoding="utf-8")
        record: dict[str, Any] = {"action": action_id, "args": given, "started": _now(), "by": by}
        _write(base / f"{key}.json", record)
        runner = [sys.executable, "-P", "-m", "keel.runner", str(base / f"{key}.exit"), str(lock)]
        with (base / f"{key}.in").open("rb") as given_in, (base / f"{key}.log").open("wb") as log:
            process = subprocess.Popen(  # noqa: S603 - the command is an approved action's own script
                [*runner, *command],
                stdin=given_in,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=cwd,
                env=dict(env),
                start_new_session=True,
                pass_fds=(lock,),
            )
        _write(base / f"{key}.json", {**record, "pid": process.pid})
    finally:
        os.close(lock)  # the runner and the script keep it held
    threading.Thread(target=process.wait, daemon=True).start()  # reap it if we are still here
    deadline = time.monotonic() + START_WAIT
    while True:
        run = one(root, key)
        if run.state != "running" or time.monotonic() >= deadline:
            return run
        time.sleep(0.05)


def _gone(lock: Path, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _alive(lock):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def stop(
    root: Path, action_id: str, args: Mapping[str, str] | None = None, *, grace: float = 5.0
) -> int:
    """Stop the running copies of an action (only the one with `args`, when given) and everything they started.
    Returns how many. Only a run whose lock is held is signalled, so only processes Keel started are touched."""
    base = _folder(root)
    matched = [
        r
        for r in listing(root)
        if r.action == action_id
        and r.state == "running"
        and (args is None or r.args == _given(args))
    ]
    for run in matched:
        record = _read(base / f"{run.key}.json")
        pid = record.get("pid")
        if not isinstance(pid, int) or pid <= 1:
            raise ConflictError(f"{action_id} is still starting: try again in a moment")
        _write(base / f"{run.key}.json", {**record, "stopped": _now()})
        lock = base / f"{run.key}.lock"
        for number, seconds in ((signal.SIGTERM, grace), (signal.SIGKILL, 2.0)):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, number)
            if _gone(lock, seconds):
                break
        else:
            raise ConflictError(
                f"{action_id} did not stop: a process it started has left its group; stop it by hand"
            )
    return len(matched)


def forget(root: Path, action_id: str) -> None:
    """Drop the records and logs of an action's runs (stop them first)."""
    base = _folder(root)
    for run in listing(root):
        if run.action == action_id and run.state != "running":
            for suffix in ("json", "log", "exit", "lock", "in"):
                (base / f"{run.key}.{suffix}").unlink(missing_ok=True)


def tail(root: Path, key: str, *, lines: int | None = None) -> str:
    """The end of a run's output, with the workspace's secrets removed."""
    from keel.scrub import Scrubber
    from keel.store import Workspace

    one(root, key)
    try:
        with (_folder(root) / f"{key}.log").open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - 4 * LOG_READ))
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    text = Scrubber(Workspace.open(root)).text(_ANSI.sub("", text))[-LOG_READ:]
    if lines is not None:
        text = "\n".join(text.rstrip("\n").split("\n")[-lines:])
    return text
