"""`keel crew`: queue work, run it, see where it stands, answer what it asks. Telegram is the one already linked for
this machine (`keel extensions add telegram`); without it, questions wait in `keel crew status`."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from keel import backlog, chat, coach, crew, crew_log, crew_phone, notify, roles, skills, team
from keel.errors import KeelError
from keel.model import Item
from keel.projectkey import user_dir
from keel.projects import check_project
from keel.scrub import Scrubber
from keel.store import Workspace
from keel.tools import Toolbox

PAUSE = 20  # seconds between looks for an answer while watching


FLOW_HELP = (
    "auto: the project manager sizes the job and picks the team. research: a question, answered. write: a writer drafts it. quick: worker "
    "then QA. full: planner, worker, QA. ui: full with a designer"
)
FLOW_CHOICES = ["auto", "research", "write", "quick", "full", "ui"]


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    top = commands.add_parser(
        "crew",
        help="headless agents work your tagged todos, one per project, and ask only when they must",
        description="Tag todos with `keel crew add`, then `keel crew run`. Each runs in its project's repository "
        "(guard installed, nothing uncommitted), commits locally, never pushes, and goes to testing. Settings: "
        "the workspace's crew/config.json.",
    )
    ask = commands.add_parser(
        "ask",
        parents=parents,
        help="hand one project's agent a job: keel ask @project what to do",
        description="Adds a todo for the project and queues it for the crew; a job naming a backlog item "
        "(@backlog:<code>) queues that item instead. The agent is briefed with the job, your Smriti memory and "
        "what you decided before. --run works the queue now.",
    )
    ask.add_argument("project", help="@name of a project in this workspace")
    ask.add_argument("job", nargs="+")
    ask.add_argument("--run", action="store_true", help="run the crew now")
    ask.add_argument("--flow", choices=FLOW_CHOICES, help=FLOW_HELP)
    sub = top.add_subparsers(dest="crew_command", required=True)
    add = sub.add_parser("add", parents=parents, help="put todos in the crew's queue")
    add.add_argument("ids", nargs="+")
    add.add_argument("--flow", choices=FLOW_CHOICES, help=FLOW_HELP)
    remove = sub.add_parser("remove", parents=parents, help="take todos out of the queue")
    remove.add_argument("ids", nargs="+")
    run = sub.add_parser(
        "run", parents=parents, help="work the queue until it needs you or is empty"
    )
    run.add_argument(
        "--watch", action="store_true", help="stay on, taking answers and new tasks (Ctrl-C ends)"
    )
    run.add_argument("--project", dest="project_only", help="work only this project's tasks")
    sub.add_parser("status", parents=parents, help="what is queued, held or waiting for you")
    sub.add_parser(
        "prompts",
        parents=parents,
        help="by month: what your prompts left out, how much was redone and what a job cost",
    )
    sub.add_parser("chat-turn", parents=parents)  # started by the web page: one answer of the chat
    reply = sub.add_parser("answer", parents=parents, help="answer a waiting task")
    reply.add_argument("id")
    reply.add_argument("text", nargs="+")
    skill = sub.add_parser(
        "skills",
        parents=parents,
        help="skill files your roles follow: list, add, check for newer ones, accept",
        description="add <role> <address of a skill.md> | remove <role> <address> | check | accept <name>",
    )
    skill.add_argument("act", nargs="?", choices=["add", "remove", "check", "accept"])
    skill.add_argument("args", nargs="*")
    approve = sub.add_parser("approve", parents=parents, help="approve a role's document")
    approve.add_argument("id")
    approve.add_argument(
        "--kind", choices=list(team.FLOW_OF), help="change the team a brief suggests"
    )


def _telegram(ws: Workspace) -> tuple[crew.Tell, Callable[[], None]]:
    """How to send a job's news and how to take taps and replies, using the machine's linked Telegram if there is
    one. What arrives is acted on as it is read (see `keel.crew_phone`)."""
    home = user_dir()
    config = notify.load_config(home)

    def tell(task: str, text: str) -> None:
        if config is None:
            return
        try:
            crew_phone.tell(config, home, ws, task, text)
        except KeelError as error:
            print(f"keel crew: the question was not sent ({error}).", file=sys.stderr)

    def listen() -> None:
        if config is not None:
            with contextlib.suppress(KeelError):
                notify.poll_once(config, home)

    return tell, listen


def _set_tag(workspace: Workspace, task: str, on: bool) -> None:
    item = workspace.get_item(crew.TODOS, task)
    tags = tuple(t for t in item.tags if t != crew.TAG) + ((crew.TAG,) if on else ())
    workspace.update_item(replace(item, tags=tags))


def _tag(workspace: Workspace, ids: list[str], on: bool) -> int:
    for task in ids:
        _set_tag(workspace, task, on)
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
        elif why == "limited":
            print(f"limited  {task}: {state[task].get('question', '')}")
        elif why == "approval":
            print(f"APPROVE  {task}: {state[task].get('question', '')} (keel crew approve {task})")
        elif why == "running":
            check = state[task].get("checking")
            print(f"working  {task}" + (f": checking, {check}" if check else ""))
        else:
            print(f"held     {task}: {why}")
    done = [t for t, e in state.items() if e.get("status") == "done"]
    if done:
        print("done, for you to check: " + ", ".join(done))
    if not chosen and not held and not done:
        print("The queue is empty: `keel crew add <todo>`.")
    return 0


def _prompts(workspace: Workspace) -> int:
    rows = coach.report(workspace)
    if not rows:
        print("Nothing sent yet.")
    for row in rows:
        print(
            f"{row['month']}  {row['prompts']} prompt(s), {row['missing']:g} missing each; {row['jobs']} job(s): "
            f"{row['sendbacks']:g} send-backs, {row['followups']:g} follow-ups, {row['reverts']:g} reverts, "
            f"${row['cost']:.2f} each"
        )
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


def _skills(ws: Workspace, cfg: crew.Config, act: str | None, words: list[str]) -> int:
    every = {role: list(urls) for role, urls in cfg.skills.items()}
    if act in {"add", "remove"}:
        if len(words) != 2 or words[0] not in roles.ROLES:
            raise KeelError(f"keel crew skills {act} <{'|'.join(roles.ROLES)}> <address>")
        role, url = words
        urls = [u for u in every.get(role, []) if u != url]
        if act == "add":
            skills.keep(ws.root, url)
            urls.append(url)
        every[role] = urls
        crew.save_setting(ws.root, "skills", every)
        print(f"{role}: {', '.join(skills.name_of(u) for u in urls) or 'no skills'}")
        return 0
    if act == "check":
        for url in sorted({u for urls in every.values() for u in urls}):
            diff = skills.check(ws.root, url)
            name = skills.name_of(url)
            print(
                f"{name}: changed; `keel crew skills accept {name}`\n{diff}"
                if diff
                else f"{name}: same"
            )
        return 0
    if act == "accept":
        if not words or not skills.accept(ws.root, words[0]):
            raise KeelError("nothing waiting under that name; run `keel crew skills check` first")
        print(f"{words[0]}: updated.")
        return 0
    for role, urls in every.items():
        print(f"{role}: {', '.join(skills.name_of(u) for u in urls)}")
    if not every:
        print(
            "No skills. Add one: keel crew skills add qa https://example.com/skills/testing/skill.md"
        )
    return 0


def _write_request(ws: Workspace, task: str, text: str) -> None:
    folder = crew.documents_path(ws.root, task)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request.md").write_text(text, encoding="utf-8")


def _keep_terms(ws: Workspace, task: str, job: str) -> None:
    """The job's own `Files:` and `Budget:`, kept only when its words set them."""
    if terms := {name: v for name, v in coach.terms(job).items() if v not in (None, [])}:
        crew.remember(ws.root, task, **terms)


def _from_backlog(ws: Workspace, chosen: str, job: str, items: list[Item], flow: str) -> str:
    """The first item named becomes the job, so no second todo is made; its id."""
    item = items[0]
    project = next((str(i.fields["project"]) for i in items if i.fields.get("project")), chosen)
    check_project(ws, project)
    text = Scrubber(ws).text(backlog.copy(items, job, datetime.datetime.now()))
    if item.state in crew.FINISHED:  # the owner said so; testing has no way straight back to open
        item = ws.move_through(crew.TODOS, item.id, backlog.reopened(item.state))
        fields = {k: v for k, v in item.fields.items() if k != "drop_reason"}
        ws.update_item(replace(item, fields=fields))
    if not item.fields.get("project"):
        item = ws.get_item(crew.TODOS, item.id)
        ws.update_item(replace(item, fields={**item.fields, "project": project}))
    crew.forget(ws.root, item.id)  # an earlier job's progress: this one starts at its first step
    if flow:
        crew.remember(ws.root, item.id, flow=flow)
    _keep_terms(ws, item.id, job)
    _write_request(ws, item.id, text)
    crew_log.add(ws.root, item.id, "you", text)
    _set_tag(ws, item.id, True)  # last: nothing runs it before it has its request
    return item.id


def add_task(
    ws: Workspace, name: str, job: str, flow: str = "", client: str = "cli", reopen: bool = False
) -> str:
    """One todo for the project, queued for the crew; its id. A job that names a backlog item (`@backlog:`) is
    that item."""
    project = name.removeprefix("@")
    if items := backlog.resolve(ws, job, reopen):
        return _from_backlog(ws, project, job, items, flow)
    check_project(ws, project)
    named = coach.goal(job) or job
    words = re.sub(r"[^a-z0-9]+", "-", named.lower()).strip("-")[:40].rstrip("-") or "job"
    task = f"{project}-{words}"
    taken = {item.id for item in ws.list_items(crew.TODOS)}
    number = 2
    while task in taken:
        task, number = f"{project}-{words}-{number}", number + 1
    title = named if len(named) <= 80 else named[:79] + "…"
    Toolbox(ws, client=client).call(
        "add_item",
        {
            "collection": crew.TODOS,
            "id": task,
            "title": title,
            "description": job,
            "fields": {"project": project},
            "tags": [crew.TAG],
        },
    )
    if flow:
        crew.remember(ws.root, task, flow=flow)
    _keep_terms(ws, task, job)
    _write_request(ws, task, Scrubber(ws).text(job) + "\n")  # the owner's exact words
    crew_log.add(ws.root, task, "you", job)
    return task


def _worth_staying(ws: Workspace, args: argparse.Namespace) -> bool:
    """A runner stays while a job waits for Claude's limit to reset, and one the page started also while a question of
    its project may be answered from the phone."""
    if time.monotonic() > args.until:
        return False
    phone = bool(args.project_only) and notify.load_config(user_dir()) is not None
    for task, entry in crew.load_state(ws.root).items():
        status = entry.get("status")
        if status == "limited" or (phone and status in {"waiting", "approval"}):
            with contextlib.suppress(KeelError):
                project = ws.get_item(crew.TODOS, task).fields.get("project")
                if args.project_only in {None, project}:
                    return True
    return False


def run(args: argparse.Namespace, workspace: Callable[[], Workspace]) -> int:
    ws = workspace()
    if args.command == "ask":
        project, job = args.project.removeprefix("@"), " ".join(args.job)
        # no model in a terminal: say what the prompt leaves out, and queue it all the same
        left_out = coach.gaps(ws, project, job, args.flow or "")
        try:
            task = add_task(ws, args.project, job, args.flow or "")
        except backlog.Finished as refused:
            code, was = refused.item.id, refused.item.state
            raise KeelError(
                f"{code} is {was}. Move it back first (keel move todos {code} "
                f"{backlog.reopened(was)}), then ask again"
            ) from None
        coach.sent(ws, "", project, args.flow or "", job, task, left_out)
        if left_out:
            print(f"Not in your prompt: {', '.join(coach.TITLES[g] for g in left_out)}.")
        print(f"{task}: queued for the crew.")
        if not args.run:
            print("Start it with `keel crew run`.")
            return 0
        args.crew_command, args.watch, args.project_only = "run", False, None
    which = args.crew_command
    if which in {"add", "remove"}:
        if which == "add" and args.flow:
            for task in args.ids:
                crew.remember(
                    ws.root, task, flow=args.flow, stages=[], step=0, session="", status=""
                )
        return _tag(ws, args.ids, which == "add")
    cfg = crew.load_config(ws.root)
    if which == "skills":
        return _skills(ws, cfg, args.act, args.args)
    if which == "status":
        return _status(ws, cfg)
    if which == "prompts":
        return _prompts(ws)
    if which == "chat-turn":
        chat.turn(ws)
        return 0
    if which == "approve":
        if not crew.approve(ws, args.id, args.kind or ""):
            print(f"keel crew: {args.id} is not waiting for approval.", file=sys.stderr)
            return 1
        print(f"{args.id}: approved; the next `keel crew run` carries on.")
        return 0
    if which == "answer":
        if not crew.answer(ws, args.id, " ".join(args.text)):
            print(f"keel crew: {args.id} is not waiting for an answer.", file=sys.stderr)
            return 1
        print(f"{args.id}: answered; the next `keel crew run` carries on.")
        return 0
    if not shutil.which("claude"):
        raise KeelError("the `claude` command is not on the path")
    tell, listen = _telegram(ws)
    args.until = time.monotonic() + 12 * 3600
    # a runner for one project needs no lock of its own: each turn locks its project
    alone = contextlib.nullcontext() if args.project_only else _only_one(ws.root)
    with alone, crew_phone.running(args.project_only or "*"):
        while True:
            state = crew.load_state(ws.root)
            if any(e.get("status") in {"waiting", "approval", "limited"} for e in state.values()):
                listen()
            results = crew.run_round(ws, cfg, crew.run_claude, tell, project=args.project_only)
            for task, status in results.items():
                print(f"{task}: {status}", flush=True)
            if all(status.startswith("not started") for status in results.values()):
                if not args.watch and not _worth_staying(ws, args):
                    return _status(ws, cfg)
                time.sleep(PAUSE)
