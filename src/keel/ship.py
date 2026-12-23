"""The last step of a job, each part only on the owner's click: try the work, then send it. Agents never push; this
does, through the guard's one-time approval, to main or master only, and never by force."""

from __future__ import annotations

import atexit
import contextlib
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from keel import guard, team
from keel.errors import ConflictError, KeelError, ValidationError

MAIN = {"main", "master"}
NETWORK_SECONDS = 180
START_SECONDS = 30
_previews: dict[str, tuple[subprocess.Popen[bytes], str]] = {}


def _git(folder: Path, *args: str) -> tuple[int, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # ask nothing: nobody can answer
    env.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=NETWORK_SECONDS,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return 1, type(error).__name__
    return done.returncode, (done.stdout if done.returncode == 0 else done.stderr).strip()


def publishes(folder: Path) -> bool:
    """Whether a push starts a workflow, which for a site means it goes live."""
    for path in (folder / ".github" / "workflows").glob("*.y*ml"):
        with contextlib.suppress(OSError):
            if "push:" in path.read_text(encoding="utf-8", errors="replace"):
                return True
    return False


def plan(folder: Path) -> dict[str, Any]:
    """What a push of this repository would send, and why it cannot happen if it cannot. Looks only; no network."""
    code, branch = _git(folder, "branch", "--show-current")
    branch = branch if code == 0 else ""
    upstream = _git(folder, "rev-parse", "--abbrev-ref", "@{upstream}")[0] == 0
    commits = []
    if upstream:
        _, log = _git(folder, "log", "--format=%h%x09%s", "@{upstream}..HEAD")
        commits = [
            dict(zip(("hash", "subject"), line.split("\t", 1), strict=False))
            for line in log.splitlines()
        ]
    why = ""
    if branch not in MAIN:
        why = f"it is on {branch or 'no branch'}; only main or master is pushed from here"
    elif not upstream:
        why = "it has no remote branch to push to"
    elif not commits:
        why = "there is nothing to push"
    elif _git(folder, "status", "--porcelain")[1]:
        why = "it has uncommitted changes, so the check would not be of what is pushed"
    head = _git(folder, "rev-parse", "HEAD")[1]
    said = {"branch": branch, "commits": commits, "head": head, "why": why}
    return {**said, "publishes": publishes(folder)}


def ship(folder: Path, workspace: Path, check: list[str], head: str = "") -> list[dict[str, str]]:
    """Check again, then push. Anything unexpected stops it and says why; nothing is ever forced.

    `head` is the commit the owner was shown: anything committed since then stops it."""
    ready = plan(folder)
    if ready["why"]:
        raise ConflictError(f"not pushed: {ready['why']}")
    if head and head != ready["head"]:
        raise ConflictError("not pushed: there are newer commits than the ones you saw; look again")
    code, said = _git(folder, "fetch", "--quiet")
    if code:
        raise ConflictError(f"not pushed: the remote could not be reached ({said[-200:]})")
    if _git(folder, "rev-list", "--count", "HEAD..@{upstream}")[1] != "0":
        raise ConflictError("not pushed: the remote has moved on; bring those commits in first")
    if check and (broke := team.run_check(folder, check)):
        raise ConflictError(f"not pushed: `{' '.join(check)}` fails: {broke[-600:]}")
    remote = _git(folder, "config", f"branch.{ready['branch']}.remote")[1]
    target = _git(folder, "config", f"branch.{ready['branch']}.merge")[1]
    guard.approve_push(folder, guard.load_config(workspace), 5)
    try:  # exactly the commit that was checked, to exactly the branch this one follows
        code, said = _git(folder, "push", "--quiet", remote, f"{ready['head']}:{target}")
    finally:  # the yes was for this push; a failed one must not leave it lying there
        guard.approval_path(folder).unlink(missing_ok=True)
    if code:
        raise ValidationError(f"git push failed: {said[-600:]}")
    return list(ready["commits"])


# -- trying it ---------------------------------------------------------------------------------------------------


def preview_command(folder: Path, configured: dict[str, str], port: int) -> tuple[list[str], str]:
    """How to serve a project on this machine: the owner's command for it, else what the project looks like."""
    url = f"http://localhost:{port}/"
    if command := configured.get("command"):
        address = configured.get("url", url).replace("{port}", str(port))
        return shlex.split(command.replace("{port}", str(port))), address
    if any((folder / f"hugo.{kind}").is_file() for kind in ("toml", "yaml", "json")):
        serve = ["hugo", "server", "--renderToMemory", "--noBuildLock", "--bind", "127.0.0.1"]
        serve += ["--port", str(port)]  # the lock file would leave the project with a change
        return serve, url
    if (folder / "index.html").is_file():
        # -P: a module in the project's folder is served, never imported
        return [sys.executable, "-P", "-m", "http.server", str(port), "--bind", "127.0.0.1"], url
    raise KeelError("no preview for this project: add one under previews in crew/config.json")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _answers(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def preview_url(project: str) -> str:
    running = _previews.get(project)
    return running[1] if running and running[0].poll() is None else ""


def start_preview(project: str, folder: Path, configured: dict[str, str]) -> str:
    if url := preview_url(project):
        return url
    port = _free_port()
    command, url = preview_command(folder, configured, port)
    try:
        process = subprocess.Popen(
            command,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as error:
        raise KeelError(f"{command[0]} could not be started ({type(error).__name__})") from None
    _previews[project] = (process, url)
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline and process.poll() is None and not _answers(port):
        time.sleep(0.2)
    if process.poll() is not None:
        _previews.pop(project, None)
        raise KeelError(f"the preview stopped at once: run `{' '.join(command)}` to see why")
    return url


def stop_preview(project: str) -> bool:
    running = _previews.pop(project, None)
    if not running or running[0].poll() is not None:
        return False
    with contextlib.suppress(OSError):
        os.killpg(running[0].pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        running[0].wait(timeout=5)
    return True


def stop_all() -> None:
    for project in list(_previews):
        stop_preview(project)


atexit.register(stop_all)
