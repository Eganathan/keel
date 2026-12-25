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

from keel import (
    backlog,
    chat,
    crew,
    crew_log,
    crew_phone,
    goals,
    jobtext,
    notify,
    platforms,
    roles,
    skills,
    team,
)
from keel.errors import KeelError
from keel.model import Item
from keel.projectkey import user_dir
from keel.projects import check_project, project_dir, project_paths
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
    ls = sub.add_parser("ls", parents=parents, help="every job: its state, date and cost")
    ls.add_argument("--project", dest="ls_project", help="only this project's jobs")
    ls.add_argument("--all", action="store_true", help="finished and dropped jobs too")
    show = sub.add_parser("show", parents=parents, help="one job: what each role did and said")
    show.add_argument("id")
    platform = sub.add_parser(
        "platform",
        parents=parents,
        help="each project's platform and check, and the standard skills and specs",
        description="With no words: list them. `fetch` saves the standard skills and specs your projects need; "
        "`<project> <platform>` chooses one (`auto` goes back to what the files say).",
    )
    platform.add_argument("words", nargs="*")
    allow = sub.add_parser(
        "allow",
        parents=parents,
        help="allow a project's check command, or the workspace's own crew permissions, on this machine",
    )
    allow.add_argument("project", nargs="?", default="")
    goal = sub.add_parser(
        "plan",
        parents=parents,
        help="one goal, many tasks: an agent that only reads splits it into jobs; you approve them in keel ui",
    )
    goal.add_argument("goal_project", metavar="project")
    goal.add_argument("words", nargs="+", metavar="goal")
    sub.add_parser("goal-turn", parents=parents).add_argument("goal")  # started by Keel itself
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


def _news(text: str) -> None:
    """News that belongs to no single job, to the linked Telegram if there is one."""
    home = user_dir()
    if (config := notify.load_config(home)) is None:
        return
    try:
        notify.send(config, home, None, text, notify.open_api(config, home))
    except KeelError as error:
        print(f"keel crew: the news was not sent ({error}).", file=sys.stderr)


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
    done = [
        i.id
        for i in workspace.list_items(crew.TODOS, skip_invalid=True)
        if state.get(i.id, {}).get("status") == "done" and i.state not in crew.CLOSED
    ]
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


def _plain(text: str) -> str:
    """An agent's words for a terminal: nothing that moves the cursor or changes its colours."""
    return re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def _ls(ws: Workspace, project: str, every: bool) -> int:
    state = crew.load_state(ws.root)
    rows = []
    for item in ws.list_items(crew.TODOS, skip_invalid=True):
        if crew.TAG not in item.tags or (item.state in crew.CLOSED and not every):
            continue
        where = str(item.fields.get("project") or "")
        if project and where != project:
            continue
        entry = state.get(item.id, {})
        at = float(entry.get("since") or 0)
        when = datetime.datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M") if at else "-"
        said = str(entry.get("status") or "queued")
        if said == "running" and not crew.is_working(ws.root, entry, where):
            said = "stopped"
        if item.state in crew.CLOSED:
            said = item.state
        rows.append((when, said, f"${float(entry.get('cost', 0)):.2f}", where, item.id))
    for when, said, cost, where, task in sorted(rows, reverse=True):
        print(f"{when:16}  {said:9}  {cost:>7}  {where:16}  {task}")
    if not rows:
        print("No crew jobs." if every else "No open crew jobs (--all shows finished ones).")
    return 0


def _show(ws: Workspace, task: str) -> int:
    item = ws.get_item(crew.TODOS, task)
    if crew.TAG not in item.tags:
        raise KeelError(f"{task} is not one of the crew's jobs")
    entry = crew.load_state(ws.root).get(task, {})
    print(_plain(f"{task}: {item.title}"))
    print(f"{item.state} · {entry.get('status') or 'queued'} · ${float(entry.get('cost', 0)):.2f}")
    if question := str(entry.get("question") or ""):
        print(_plain(f"\n{question}"))
    past = crew.history(ws.root, task).strip()
    print("\n" + (_plain(past) if past else "Nothing has run yet."))
    return 0


def _folders(ws: Workspace) -> dict[str, Path]:
    base = project_dir(ws)
    return {p: base / where for p, where in project_paths(ws).items() if (base / where).is_dir()}


def _platform(ws: Workspace, cfg: crew.Config, words: list[str]) -> int:
    folders = _folders(ws)
    if words == ["fetch"]:
        kinds = [platforms.of(f, cfg.platforms.get(p, "")) for p, f in folders.items()]
        got, failed = platforms.fetch_standard(ws.root, kinds)
        print(f"Saved: {', '.join(got)}" if got else "Nothing new to save.")
        for line in failed:
            print(f"not saved: {line}", file=sys.stderr)
        return 1 if failed else 0
    if words:
        if len(words) != 2 or words[0] not in folders:
            raise KeelError("keel crew platform <project> <platform>")
        project, kind = words
        if kind != "auto" and kind not in platforms.PLATFORMS:
            raise KeelError(f"a platform is one of: {', '.join(platforms.PLATFORMS)}, auto")
        rest = {p: k for p, k in cfg.platforms.items() if p != project}
        crew.save_setting(ws.root, "platforms", rest if kind == "auto" else {**rest, project: kind})
        print(f"{project}: {kind}")
        return 0
    for project, folder in sorted(folders.items()):
        kind = platforms.of(folder, cfg.platforms.get(project, "")) or "-"
        wanted, held = crew.project_check(ws.root, cfg, project, folder)
        check = wanted or " ".join(team.check_command(folder, "")) or "no check"
        wait = f"  (not allowed yet: keel crew allow {project})" if held else ""
        print(f"{project:18}  {kind:8}  {check}{wait}")
    return 0


def _allow(ws: Workspace, cfg: crew.Config, project: str) -> int:
    if os.environ.get("KEEL_ACTOR") == crew.TAG:
        raise KeelError("only the owner allows a command")
    if not project:
        if not (asked := crew.widened(cfg)):
            print("crew/config.json asks for nothing beyond Keel's own permissions.")
            return 0
        crew.allow(ws.root, "permissions", "", asked)
        print(f"Allowed on this machine: mode {asked[0]}; {', '.join(asked[1])}")
        return 0
    folders = _folders(ws)
    if project not in folders:
        raise KeelError(f"there is no project called {project}")
    wanted, _ = crew.project_check(ws.root, cfg, project, folders[project])
    if not wanted:
        print(f"{project} has no command waiting for a yes.")
        return 0
    crew.allow(ws.root, "checks", project, wanted)
    print(f"{project}: Keel may run `{wanted}` on this machine, and its crew may run:")
    print(f"  {', '.join(platforms.tools_for(wanted)) or 'nothing more'}")
    return 0


def _write_request(ws: Workspace, task: str, text: str) -> None:
    folder = crew.documents_path(ws.root, task)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request.md").write_text(text, encoding="utf-8")


def _keep_terms(ws: Workspace, task: str, job: str) -> None:
    """The job's own `Files:` and `Budget:`, kept only when its words set them."""
    if terms := {name: v for name, v in jobtext.terms(job).items() if v not in (None, [])}:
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
    ws: Workspace,
    name: str,
    job: str,
    flow: str = "",
    client: str = "cli",
    reopen: bool = False,
    entry: dict[str, Any] | None = None,
) -> str:
    """One todo for the project, queued for the crew; its id. A job that names a backlog item (`@backlog:`) is
    that item."""
    project = name.removeprefix("@")
    if items := backlog.resolve(ws, job, reopen):
        return _from_backlog(ws, project, job, items, flow)
    check_project(ws, project)
    named = jobtext.goal(job) or job
    words = re.sub(r"[^a-z0-9]+", "-", named.lower()).strip("-")[:40].rstrip("-") or "job"
    task = f"{project}-{words}"
    taken = {item.id for item in ws.list_items(crew.TODOS)}
    number = 2
    while task in taken:
        task, number = f"{project}-{words}-{number}", number + 1
    title = named if len(named) <= 80 else named[:79] + "…"
    if entry:  # first, since a runner may take the job the moment it is there
        crew.remember(ws.root, task, flow=flow, **entry)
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
    if named == job:  # no name was given, only the request: the manager may name it
        crew.remember(ws.root, task, first_words=title)
    _keep_terms(ws, task, job)
    _write_request(ws, task, Scrubber(ws).text(job) + "\n")  # the owner's exact words
    crew_log.add(ws.root, task, "you", job)
    return task


def _worth_staying(ws: Workspace, args: argparse.Namespace) -> bool:
    """A runner stays while a job waits for Claude's limit to reset, and one the page started also while a question of
    its project may be answered from the phone."""
    if time.monotonic() > args.until:
        return False
    if args.project_only and crew.replaced(ws.root, args.project_only):
        return False  # one waiting runner for each project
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
        job = " ".join(args.job)
        try:
            task = add_task(ws, args.project, job, args.flow or "")
        except backlog.Finished as refused:
            code, was = refused.item.id, refused.item.state
            raise KeelError(
                f"{code} is {was}. Move it back first (keel move todos {code} "
                f"{backlog.reopened(was)}), then ask again"
            ) from None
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
    if which == "ls":
        return _ls(ws, args.ls_project or "", args.all)
    if which == "show":
        return _show(ws, args.id)
    if which == "platform":
        return _platform(ws, cfg, args.words)
    if which == "allow":
        return _allow(ws, cfg, args.project)
    if which == "goal-turn":
        goals.turn(ws, args.goal, tell=_news)
        return 0
    if which == "plan":
        goal = goals.new(ws, args.goal_project.removeprefix("@"), " ".join(args.words))
        print(f"{goal}: being planned. See and approve the plan in `keel ui`, on the Crew page.")
        return 0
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
    if args.project_only:
        crew.take_over(ws.root, args.project_only)
    with alone, crew_phone.running(args.project_only or "*"):
        while True:
            state = crew.load_state(ws.root)
            if any(e.get("status") in {"waiting", "approval", "limited"} for e in state.values()):
                listen()
            results = crew.run_round(ws, cfg, crew.run_claude, tell, project=args.project_only)
            for task, status in results.items():
                print(f"{task}: {status}", flush=True)
            goals.went(ws, results, args.project_only)
            if all(status.startswith("not started") for status in results.values()):
                if not args.watch and not _worth_staying(ws, args):
                    return _status(ws, cfg)
                time.sleep(PAUSE)
