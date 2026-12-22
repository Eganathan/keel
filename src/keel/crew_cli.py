"""`keel crew`: queue work, run it, see where it stands, answer what it asks. Telegram is the one already linked for
this machine (`keel extensions add telegram`); without it, questions wait in `keel crew status`."""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from keel import crew, notify
from keel.errors import KeelError
from keel.projectkey import user_dir
from keel.store import Workspace

PAUSE = 20  # seconds between looks for an answer while watching


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    top = commands.add_parser(
        "crew",
        help="headless agents work your tagged todos, one per project, and ask only when they must",
        description="Tag todos with `keel crew add`, then `keel crew run`. Each runs in its project's repository "
        "(guard installed, nothing uncommitted), commits locally, never pushes, and goes to testing. Settings: "
        "the workspace's crew/config.json.",
    )
    sub = top.add_subparsers(dest="crew_command", required=True)
    add = sub.add_parser("add", parents=parents, help="put todos in the crew's queue")
    add.add_argument("ids", nargs="+")
    remove = sub.add_parser("remove", parents=parents, help="take todos out of the queue")
    remove.add_argument("ids", nargs="+")
    run = sub.add_parser(
        "run", parents=parents, help="work the queue until it needs you or is empty"
    )
    run.add_argument(
        "--watch", action="store_true", help="stay on, taking answers and new tasks (Ctrl-C ends)"
    )
    sub.add_parser("status", parents=parents, help="what is queued, held or waiting for you")
    reply = sub.add_parser("answer", parents=parents, help="answer a waiting task")
    reply.add_argument("id")
    reply.add_argument("text", nargs="+")


def _key(task: str) -> str:
    return f"crew-{task}"


def _telegram() -> tuple[crew.Tell, Callable[[list[str]], dict[str, str]]]:
    """How to send a question and how to collect replies, using the machine's linked Telegram if there is one."""
    home = user_dir()
    config = notify.load_config(home)

    def tell(task: str, text: str) -> None:
        if config is None:
            return
        try:
            notify.send(config, home, _key(task), text)
        except KeelError as error:
            print(f"keel crew: the question was not sent ({error}).", file=sys.stderr)

    def replies(waiting: list[str]) -> dict[str, str]:
        if config is None or not waiting:
            return {}
        with contextlib.suppress(KeelError):
            notify.poll_once(config, home)
        found = {task: "\n".join(notify.take_inbox(home, _key(task))) for task in waiting}
        return {task: text for task, text in found.items() if text}

    return tell, replies


def _tag(workspace: Workspace, ids: list[str], on: bool) -> int:
    for task in ids:
        item = workspace.get_item(crew.TODOS, task)
        tags = tuple(t for t in item.tags if t != crew.TAG) + ((crew.TAG,) if on else ())
        workspace.update_item(replace(item, tags=tags))
        print(f"{task}: {'queued for the crew' if on else 'taken out of the queue'}.")
    return 0


def _status(workspace: Workspace, cfg: crew.Config) -> int:
    state = crew.load_state(workspace.root)
    chosen, held = crew.pick(workspace, cfg.max_parallel)
    for item in chosen:
        print(f"ready    {item.id}: {item.title}")
    for task, why in held.items():
        if why == "waiting":
            print(f"WAITING  {task}: {state[task].get('question', '')}")
        else:
            print(f"held     {task}: {why}")
    done = [t for t, e in state.items() if e.get("status") == "done"]
    if done:
        print("done, for you to check: " + ", ".join(done))
    if not chosen and not held and not done:
        print("The queue is empty: `keel crew add <todo>`.")
    return 0


@contextlib.contextmanager
def _only_one(root: Path) -> Any:
    lock = root / "local" / "crew.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        other = int(lock.read_text(encoding="utf-8"))
        os.kill(other, 0)
    except (OSError, ValueError):
        pass
    else:
        raise KeelError(f"a crew is already running (process {other})")
    lock.write_text(str(os.getpid()), encoding="utf-8")
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def run(args: argparse.Namespace, workspace: Callable[[], Workspace]) -> int:
    ws = workspace()
    which = args.crew_command
    if which in {"add", "remove"}:
        return _tag(ws, args.ids, which == "add")
    cfg = crew.load_config(ws.root)
    if which == "status":
        return _status(ws, cfg)
    if which == "answer":
        if not crew.answer(ws, args.id, " ".join(args.text)):
            print(f"keel crew: {args.id} is not waiting for an answer.", file=sys.stderr)
            return 1
        print(f"{args.id}: answered; the next `keel crew run` carries on.")
        return 0
    if not shutil.which("claude"):
        raise KeelError("the `claude` command is not on the path")
    tell, replies = _telegram()
    with _only_one(ws.root):
        while True:
            state = crew.load_state(ws.root)
            waiting = [t for t, e in state.items() if e.get("status") == "waiting"]
            for task, text in replies(waiting).items():
                crew.answer(ws, task, text)
            results = crew.run_round(ws, cfg, crew.run_claude, tell)
            for task, status in results.items():
                print(f"{task}: {status}", flush=True)
            if all(status.startswith("not started") for status in results.values()):
                if not args.watch:
                    return _status(ws, cfg)
                time.sleep(PAUSE)
