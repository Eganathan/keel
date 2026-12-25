"""The `keel` command. Reads and writes go through the same Toolbox the MCP server uses, so a person at the
terminal and an agent get the same checks, the same masking and the same audit trail (client "cli")."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from keel import (
    __version__,
    actions_cli,
    addons_cli,
    compact,
    crew_cli,
    docs_cli,
    evals,
    extensions_cli,
    feedback,
    guard_cli,
    hooks_cli,
    improve,
    log_cli,
    modes_cli,
    permissions_cli,
    private,
    private_cli,
    profiles,
    profiles_cli,
    quicklinks,
    registry_cli,
    secret_status,
    shot,
    usage,
)
from keel import modes as modes_mod
from keel.agents import (
    agents_md_block,
    plan_agent_files,
    write_plans,
)
from keel.assets import update_assets
from keel.bootstrap import Bootstrap
from keel.briefing_text import HOOK_BUDGET, session_start_text
from keel.briefing_text import render as render_briefing
from keel.capture import record_stop
from keel.connector_checks import record, run_check, telegram_chats
from keel.connectors import load_connectors, save_connectors, secret_ready
from keel.delta import since_last
from keel.discover import discover, overview, track, untrack
from keel.doctor import diagnose
from keel.errors import KeelError, NotFoundError, ValidationError
from keel.flow import overflow
from keel.guide import agent_guide
from keel.health import (
    apply_repairs,
    installed_drift,
    latest_backup,
    plan_repairs,
    probe,
    undo_repairs,
)
from keel.importers import (
    ImportReport,
    apply_defaults,
    bookmark_warnings,
    bookmarks_items,
    checklist_items,
    docs_items,
    import_warnings,
    json_items,
    run_import,
)
from keel.model import Collection
from keel.output import FORMATS, group_rows, project, render
from keel.presets import ensure_dropped, install_command_center, install_tracker
from keel.projects import item_folder
from keel.secrets import SecretRef, resolve
from keel.setup import setup_status
from keel.store import Workspace, find_workspace
from keel.tools import Audit, Toolbox
from keel.upgrade import FORMAT_VERSION, undo_upgrade, upgrade, workspace_format
from keel.whatsnew import begin, news_since
from keel.wiring import HOOK_COMMAND, STOP_COMMAND
from keel.work import ensure_work_fields, live_holder


def _workspace_folder(path: str | None) -> Path:
    """The workspace folder a command should use, without opening (and so without validating) it."""
    given = path or os.environ.get("KEEL_WORKSPACE")
    if given:
        base = Path(given)
        for candidate in (base, base / ".keel"):
            if (candidate / Workspace.CONFIG).is_file():
                return candidate
        raise NotFoundError(f"{base} is not a Keel workspace (no {Workspace.CONFIG})")
    found = find_workspace(Path.cwd())
    if found is None:
        raise NotFoundError("no Keel workspace here or above: run `keel init` or pass --workspace")
    return found


def _resolve_workspace(path: str | None) -> Workspace:
    return Workspace.open(_workspace_folder(path))


START = """Keel: your projects, todos and notes, kept so that people and AI agents can both use them.

Start here:
  keel init                    make a workspace in this folder
  keel ui                      open it in the browser (on a server: keel ui --help)
  keel setup                   what is left to set up

Every day:
  keel briefing                what is in flight
  keel list todos              the todos; keel show todos ID for one
  keel add todos ID --title "..." --description "..."
  keel move todos ID done      move one along
  keel search WORDS            find anything

Agents and tools:
  keel crew add TODO           give a todo to the crew; keel crew ls shows its jobs
  keel addons                  connect GitHub, a chat or a memory
  keel doctor                  check that all is well

More about one: keel COMMAND --help"""


def _common() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "-w",
        "--workspace",
        help="the workspace folder (default: KEEL_WORKSPACE, else .keel or keel.config.json found "
        "from the current folder upward)",
    )
    return parent


def _readable() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--json", action="store_true", help="print JSON instead of text")
    return parent


def _shaping(parser: argparse.ArgumentParser) -> None:
    """The options that make a read smaller or scriptable; shared by every command that lists rows."""
    parser.add_argument(
        "--fields", help="only these properties or fields, comma-separated (id is always kept)"
    )
    parser.add_argument(
        "--format",
        choices=sorted(FORMATS),
        help="one line per row: tsv (tab-separated, no header) or compact (a | b | c); "
        "--fields without --format means compact",
    )


def _where(conditions: list[str]) -> dict[str, str]:
    where: dict[str, str] = {}
    for text in conditions:
        name, sep, value = text.partition("=")
        if not sep or not name:
            raise ValidationError(
                "a --where must look like FIELD=VALUE (use * for set, ! for not set)"
            )
        where[name] = value
    return where


def _fields(args: argparse.Namespace) -> list[str]:
    return [f.strip() for f in (args.fields or "").split(",") if f.strip()]


def _shaped(
    args: argparse.Namespace, rows: Callable[[Any], list[dict[str, Any]]]
) -> Callable[[Any], list[str]] | None:
    """A renderer for `--format` (or `--fields`), or None when the normal text output applies."""
    name = args.format or ("compact" if args.fields else None)
    if name is None:
        return None
    columns = _fields(args) or ["id", "state", "title"]
    return lambda data: render(name, rows(data), columns)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keel",
        usage="keel COMMAND [options]",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=START,
        epilog="New to Keel (a person or an agent)? Run `keel agent-guide` for a one-page guide.",
    )
    parser.add_argument("--version", action="version", version=f"keel {__version__}")
    common, readable = _common(), _readable()
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", title="every command", prog="keel"
    )

    init = commands.add_parser("init", help="create a workspace (default folder: .keel)")
    init.add_argument("path", nargs="?", default=".keel")
    init.add_argument("--name", help="workspace name (default: the project folder's name)")
    init.add_argument(
        "--preset",
        choices=["tracker", "command-center"],
        help="tracker: todos, RCAs, releases, changelog, projects, docs. "
        "command-center: also Now (work by stage) and a changelog with statuses",
    )
    init.add_argument(
        "--dod",
        action="store_true",
        help="with the preset: a todo needs a changelog entry to reach testing",
    )
    init.add_argument(
        "--verify",
        action="store_true",
        help="with the preset: moving to testing needs a passing verification at the current commit",
    )

    history = commands.add_parser(
        "history",
        parents=[common, readable],
        help="who changed what and when (the write log); for what changed inside an item use git",
    )
    history.add_argument("collection", nargs="?", help="only this collection")
    history.add_argument("id", nargs="?", help="only this item")
    history.add_argument("--actor", help="only changes made by this actor")
    history.add_argument("--limit", type=int, default=20)

    projects = commands.add_parser(
        "projects",
        parents=[common, readable],
        help="list the projects and found folders; choose which folders are tracked",
    )
    projects.add_argument(
        "--root",
        help="the folder (inside the project folder) whose subfolders are looked at as projects",
    )
    projects.add_argument(
        "--auto",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="with a root: every folder there counts as a project at once, with nothing to register",
    )
    projects.add_argument(
        "--ignore", help="folder names under the root that are never suggested, comma-separated"
    )
    projects.add_argument(
        "--track", nargs="+", metavar="ID", help="track these found folders as projects"
    )
    projects.add_argument(
        "--untrack",
        nargs="+",
        metavar="ID",
        help="stop tracking these projects (a person's action)",
    )

    setup = commands.add_parser(
        "setup",
        parents=[common, readable],
        help="what is left to set up (projects, agent files, hook, MCP, docs), and how agents treat it",
    )
    setup.add_argument(
        "--mode",
        choices=["ask", "auto"],
        help="ask: agents put setup decisions to you; auto: agents decide and report",
    )
    setup.add_argument(
        "--guided",
        action="store_true",
        help="ask the questions that are yours (Telegram, permission rules) in one sitting, at a terminal",
    )

    record = commands.add_parser(
        "record",
        parents=[common],
        help="record finished work nobody recorded (the Claude Code stop hook runs this; it never fails or prints)",
    )
    record.add_argument(
        "--hook",
        action="store_true",
        help="read the stop event on standard input (what the hook does)",
    )

    capture_cmd = commands.add_parser(
        "capture",
        parents=[common],
        help="automatic recording of finished work: status, on or off",
    )
    capture_cmd.add_argument("mode", nargs="?", choices=["on", "off", "status"], default="status")

    news = commands.add_parser(
        "whats-new", parents=[common, readable], help="what changed in Keel since a version"
    )
    news.add_argument("--since", help="a version (default: the one this machine last saw)")

    feedback_cmd = commands.add_parser(
        "feedback",
        help="report a problem or an idea on the Keel repository, with a duplicate check (shows a dry run first)",
    )
    fb = feedback_cmd.add_subparsers(dest="feedback_command", required=True)
    fb_search = fb.add_parser(
        "search", parents=[common], help="look for issues like this one (open and closed)"
    )
    fb_search.add_argument("text", nargs="+")
    fb_add = fb.add_parser(
        "add",
        parents=[common],
        help="file an issue; shows what would be sent, and sends only with --submit",
    )
    fb_add.add_argument("--title", required=True)
    body = fb_add.add_mutually_exclusive_group(required=True)
    body.add_argument("--body")
    body.add_argument("--body-file", help="read the body from a file, or - for standard input")
    fb_add.add_argument("--label", choices=feedback.LABELS)
    fb_add.add_argument(
        "--comment", type=int, metavar="NUMBER", help="add this to an existing issue instead"
    )
    fb_add.add_argument("--force", action="store_true", help="file it even if similar issues exist")
    fb_add.add_argument(
        "--submit", action="store_true", help="actually send it (the default is a dry run)"
    )
    fb_repo = fb.add_parser(
        "repo", parents=[common], help="show or set the repository reports go to"
    )
    fb_repo.add_argument("name", nargs="?", help="owner/name; 'default' clears it")

    commands.add_parser("context", parents=[common, readable], help="what the workspace holds")
    commands.add_parser("collections", parents=[common, readable], help="list the collections")

    commands.add_parser(
        "agent-guide",
        parents=[common],
        help="a one-page guide for an AI agent: collections, states, commands, JSON shapes, common tasks",
    )
    schema = commands.add_parser(
        "schema",
        parents=[common, readable],
        help="how to use the collections: fields, states, allowed moves and an add example",
    )
    schema.add_argument("collection", nargs="?", help="one collection (id or title); default: all")

    lst = commands.add_parser(
        "list", parents=[common, readable], help="list the items of a collection"
    )
    lst.add_argument("collection")
    lst.add_argument(
        "--state", help="one state, a list (open,in-progress), or !state to leave a state out"
    )
    lst.add_argument("--parent")
    lst.add_argument("--project", help="only items of this project")
    lst.add_argument(
        "--where",
        action="append",
        default=[],
        metavar="FIELD=VALUE",
        help="only items whose field has this value (repeatable; * means set, ! means not set), "
        "e.g. --where assignee=human --where blocked_on=*",
    )
    lst.add_argument("--limit", type=int, default=50)
    _shaping(lst)
    lst.add_argument("--count", action="store_true", help="print only the number of items")
    lst.add_argument(
        "--group-by",
        metavar="FIELD",
        help="group by state or any field (with --count: one 'value n' line each)",
    )

    show = commands.add_parser("show", parents=[common, readable], help="show one item")
    show.add_argument("collection")
    show.add_argument("id")
    show.add_argument("--fields", help="only these properties or fields, comma-separated")

    find = commands.add_parser("search", parents=[common, readable], help="search all collections")
    find.add_argument("query", nargs="+")
    find.add_argument("--collection")
    find.add_argument("--project", help="only items of this project")
    find.add_argument("--limit", type=int, default=20)
    _shaping(find)

    brief = commands.add_parser(
        "briefing",
        parents=[common, readable],
        help="what is in flight: for a project, or the whole workspace",
    )
    brief.add_argument("--project", help="focus on this project (default: the one you are in)")
    brief.add_argument("--all", action="store_true", help="the whole workspace, whatever folder")
    brief.add_argument(
        "--hook",
        action="store_true",
        help="print Claude Code session-start JSON; silent when there is no workspace",
    )
    brief.add_argument(
        "--budget",
        type=int,
        metavar="TOKENS",
        help=f"leave out the least important lines to fit about this many tokens (--hook: default "
        f"{HOOK_BUDGET}; in-flight work and the header are never left out)",
    )
    brief.add_argument(
        "--since-last",
        action="store_true",
        help="put what changed since the last time this was run (with --hook) before the briefing",
    )

    disc = commands.add_parser(
        "discover",
        parents=[common, readable],
        help="find the project folders and register them (a dry run unless --apply)",
    )
    disc.add_argument("--apply", action="store_true", help="register the projects found")

    preset = commands.add_parser(
        "preset", parents=[common], help="install or update a preset in an existing workspace"
    )
    preset.add_argument("name", choices=["tracker", "command-center", "quick-links"])
    preset.add_argument(
        "--dod", action="store_true", help="tracker: require a changelog entry before testing"
    )
    preset.add_argument(
        "--verify",
        action="store_true",
        help="require a passing verification at the current commit before testing",
    )

    connect = commands.add_parser(
        "connect", help="set up where messages may go (references to secrets only, kept out of git)"
    )
    kinds_c = connect.add_subparsers(dest="kind", required=True)
    tg = kinds_c.add_parser("telegram", parents=[common], help="a Telegram bot and its chats")
    tg.add_argument("--name", default="telegram")
    tg.add_argument("--token-env", help="the environment variable holding the bot token")
    tg.add_argument(
        "--token-keychain", metavar="NAME", help="or the keychain entry (service keel) holding it"
    )
    tg.add_argument(
        "--chat", action="append", required=True, metavar="NAME=ID", help="a chat you may message"
    )
    cq = kinds_c.add_parser("cliq", parents=[common], help="a Zoho Cliq channel webhook")
    cq.add_argument("--name", default="cliq")
    cq.add_argument("--webhook-env", help="the environment variable holding the webhook URL")
    cq.add_argument(
        "--webhook-keychain", metavar="NAME", help="or the keychain entry (service keel) holding it"
    )

    ml = kinds_c.add_parser(
        "email", parents=[common], help="an SMTP account and the people you may mail"
    )
    ml.add_argument("--name", default="email")
    ml.add_argument("--host", required=True)
    ml.add_argument("--from", dest="sender", required=True, help="the From address")
    ml.add_argument(
        "--to",
        action="append",
        required=True,
        metavar="NAME=ADDRESS",
        help="a recipient you may mail",
    )
    ml.add_argument("--port", type=int)
    ml.add_argument("--security", choices=["starttls", "ssl", "none"], default="starttls")
    ml.add_argument("--username")
    ml.add_argument("--password-env", help="the environment variable holding the SMTP password")
    ml.add_argument(
        "--password-keychain",
        metavar="NAME",
        help="or the keychain entry (service keel) holding it",
    )

    rep = commands.add_parser(
        "report", parents=[common], help="make a PDF report from a Markdown file or the briefing"
    )
    rep.add_argument("file", nargs="?", help="a Markdown file")
    rep.add_argument("--briefing", action="store_true", help="report the briefing instead")
    rep.add_argument("--title")
    rep.add_argument("--name", help="the PDF's name, without .pdf")

    commands.add_parser(
        "secrets",
        parents=[common, readable],
        help="every secret the workspace refers to, and whether it is set (never the value)",
    )
    conns = commands.add_parser(
        "connectors",
        parents=[common, readable],
        help="list the connectors, check that they work, or list a Telegram bot's chats",
    )
    conns.add_argument(
        "action",
        nargs="?",
        choices=["list", "check", "chats"],
        default="list",
        help="check: prove each connector works without sending; chats: the chats that wrote to a bot",
    )
    conns.add_argument("name", nargs="?", help="one connector (default: all, for check)")

    flow = commands.add_parser(
        "overflow",
        parents=[common, readable],
        help="move finished work (Completed, Archived) older than the retention period from Now into the changelog",
    )
    flow.add_argument("--days", type=int, help="override the workspace's retention (default 90)")
    flow.add_argument("--apply", action="store_true", help="do it (a dry run without this)")

    keep = commands.add_parser(
        "retention", parents=[common], help="show or set how many days finished work stays in Now"
    )
    keep.add_argument("days", nargs="?", type=int, help="set it to this many days")

    snd = commands.add_parser(
        "send", parents=[common], help="send a message now (you are the confirmation)"
    )
    snd.add_argument("connector")
    snd.add_argument("--to", help="the chat's name (when the connector has several)")
    snd.add_argument("--text")
    snd.add_argument("--stdin", action="store_true", help="read the text from standard input")
    snd.add_argument("--briefing", action="store_true", help="send the briefing")
    snd.add_argument("--attach", metavar="NAME.pdf", help="a report made with `keel report`")
    snd.add_argument("--subject", help="email subject")

    add = commands.add_parser("add", parents=[common, readable], help="add an item")
    add.add_argument("collection")
    add.add_argument("id")
    add.add_argument("--title", required=True)
    add.add_argument("--description", required=True)
    add.add_argument("--parent")
    add.add_argument("--url")
    add.add_argument("--path")
    add.add_argument("--tag", action="append", default=[])
    add.add_argument("--field", action="append", default=[], metavar="NAME=VALUE")
    add.add_argument(
        "--secret",
        action="append",
        default=[],
        metavar="NAME=env:VARIABLE",
        help="a secret field, given only as a reference",
    )

    batch = commands.add_parser(
        "batch",
        parents=[common, readable],
        help="many add/update/move operations from JSON Lines (a file, or - for stdin), all or nothing",
        description='Each line is one JSON object: {"op": "add"|"update"|"move", ...that command\'s arguments}, '
        'for example {"op": "add", "collection": "todos", "id": "x", "title": "T", "description": "D"}. All '
        "lines are checked as the single commands would check them; if one fails nothing is changed.",
    )
    batch.add_argument("file", help="a JSON Lines file, or - to read standard input")
    batch.add_argument("--dry-run", action="store_true", help="check everything, write nothing")

    update = commands.add_parser(
        "update",
        parents=[common, readable],
        help="change an item: only what you give is changed (use `move` for the state)",
    )
    update.add_argument("collection")
    update.add_argument("id")
    update.add_argument("--title")
    update.add_argument("--description")
    update.add_argument("--parent")
    update.add_argument("--clear-parent", action="store_true", help="make it a top-level item")
    update.add_argument("--url")
    update.add_argument("--path")
    update.add_argument("--tag", action="append", default=[], help="replaces all the tags")
    update.add_argument("--field", action="append", default=[], metavar="NAME=VALUE")
    update.add_argument("--force", action="store_true", help="although someone else holds a claim")
    update.add_argument(
        "--secret",
        action="append",
        default=[],
        metavar="NAME=env:VARIABLE",
        help="a secret field, given only as a reference",
    )

    claim = commands.add_parser(
        "claim",
        parents=[common, readable],
        help="claim an item so no one else works on it (set KEEL_ACTOR to name this session)",
    )
    claim.add_argument("collection")
    claim.add_argument("id")
    claim.add_argument("--minutes", type=int, help="how long (default 240, at most 1440)")
    claim.add_argument("--force", action="store_true", help="take over a claim someone else holds")
    release = commands.add_parser(
        "release", parents=[common, readable], help="give up your claim on an item"
    )
    release.add_argument("collection")
    release.add_argument("id")
    release.add_argument("--force", action="store_true", help="release a claim someone else holds")

    begin = commands.add_parser(
        "start",
        parents=[common, readable],
        help="start work: claim the item, move it into work, record a branch (resume-safe)",
    )
    begin.add_argument("collection")
    begin.add_argument("id")
    begin.add_argument("--branch", help="the branch to record (default: keel/<collection>-<id>)")
    begin.add_argument("--to", dest="to_state", help="a working state to start in")
    begin.add_argument("--minutes", type=int, help="claim length (default 240)")
    begin.add_argument("--force", action="store_true", help="take over a claim someone else holds")
    note = commands.add_parser(
        "note",
        parents=[common, readable],
        help="add a dated progress or next-step note to an item, for the next session",
    )
    note.add_argument("collection")
    note.add_argument("id")
    note.add_argument("text", nargs="+")
    finish = commands.add_parser(
        "done",
        parents=[common, readable],
        help="finish work: changelog row, final state (all rules checked), release the claim",
    )
    finish.add_argument("collection")
    finish.add_argument("id")
    finish.add_argument("--note", help="what was done (for the changelog row and the notes)")
    finish.add_argument("--no-changelog", action="store_true", help="do not write a changelog row")
    finish.add_argument("--force", action="store_true", help="although someone else holds a claim")

    check = commands.add_parser(
        "verify",
        parents=[common, readable],
        help="run an item's verify command and record whether it passed (no questions asked)",
        description="Runs the command in the item's verify field, in the item's project folder, and records the "
        "result and the commit on the item, so a move that requires verification can go ahead. It runs without "
        "asking, from a terminal or an agent's shell. No MCP tool runs the command (it is item data); an agent "
        "that ran its own tests can record the outcome with the record_verification tool instead.",
    )
    check.add_argument("collection")
    check.add_argument("id")
    check.add_argument("--yes", action="store_true", help="accepted and ignored: it never asks")
    check.add_argument(
        "--timeout", type=int, default=600, help="seconds before the command is stopped"
    )
    verified = commands.add_parser(
        "mark-verified",
        parents=[common, readable],
        help="record that a doc is up to date (its project's git HEAD and today's date)",
    )
    verified.add_argument("collection")
    verified.add_argument("id")

    move = commands.add_parser(
        "move", parents=[common, readable], help="move an item to another state"
    )
    move.add_argument("collection")
    move.add_argument("id")
    move.add_argument("state")
    move.add_argument("--force", action="store_true", help="although someone else holds a claim")
    move.add_argument(
        "--through",
        action="store_true",
        help="walk the allowed moves to that state one by one, checking each rule (for work already done); "
        "all or nothing",
    )

    delete = commands.add_parser(
        "delete", parents=[common], help="delete an item (people only: agents have no delete tool)"
    )
    delete.add_argument("collection")
    delete.add_argument("id")
    delete.add_argument("--cascade", action="store_true", help="also delete its sub-items")
    delete.add_argument("--yes", action="store_true", help="do not ask for confirmation")

    imp = commands.add_parser("import", help="bring existing Markdown or JSON into a collection")
    kinds = imp.add_subparsers(dest="kind", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--collection", required=True)
    shared.add_argument("--apply", action="store_true", help="write; without it nothing is written")
    shared.add_argument(
        "--overwrite", action="store_true", help="replace items that already exist and differ"
    )
    shared.add_argument(
        "--list", action="store_true", help="list every id that would be created or updated"
    )
    shared.add_argument(
        "--state",
        help="give every imported item this state (kept as given, no walk through the workflow)",
    )
    shared.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="give every imported item this field (repeatable), e.g. --set type=release",
    )
    bmk = kinds.add_parser(
        "bookmarks",
        parents=[common, shared],
        help="a browser's exported bookmarks (HTML): folders become groups, bookmarks become links",
    )
    bmk.add_argument("file")
    chk = kinds.add_parser(
        "checklist", parents=[common, shared], help="a Markdown file of - [ ] / - [x] bullets"
    )
    chk.add_argument("file")
    chk.add_argument("--project", help="stored in the item's project field, and part of its id")
    docs = kinds.add_parser(
        "docs",
        parents=[common, shared],
        help="a folder of Markdown files, one item per file (links to the files; the text stays in them)",
        description="Imports a folder of Markdown files as items that point at the files. Each item keeps only "
        "the file's path, its title and a one-line description: the text stays in the source folder, so deleting "
        "or moving that folder leaves the items pointing at nothing.",
    )
    docs.add_argument("--project", help="the project field of every item")
    docs.add_argument(
        "--kind",
        dest="doc_kind",
        help="the kind field of every item (for example architecture)",
    )
    docs.add_argument("folder")
    docs.add_argument(
        "--root",
        help="paths are stored relative to this folder, which should be the folder that holds .keel "
        "(default: the imported folder itself)",
    )
    docs.add_argument("--tag", help="added to every item")
    js = kinds.add_parser("json", parents=[common, shared], help="a JSON list of objects")
    js.add_argument("file")
    js.add_argument("--id-key", required=True)
    js.add_argument("--title-key", required=True)
    js.add_argument("--description-key")
    js.add_argument("--url-key")
    js.add_argument("--path-key")
    js.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="KEY[=FIELD]",
        help="copy a key into a field",
    )

    confirm = commands.add_parser(
        "confirm",
        parents=[common, readable],
        help="confirm work that sat in testing: changelog rows go live, their todos done (no choice lists what waits)",
    )
    confirm.add_argument(
        "match", nargs="?", help="a keyword in the title, description, todo or version"
    )
    confirm.add_argument("--version", help="confirm this version's rows and its release")
    confirm.add_argument("--project", help="only this project")
    confirm.add_argument("--all", action="store_true", help="confirm everything waiting")
    confirm.add_argument(
        "--dry-run", action="store_true", help="say what would change, change nothing"
    )
    doctor = commands.add_parser(
        "doctor", parents=[common, readable], help="check the workspace files for problems"
    )
    doctor.add_argument("--strict", action="store_true", help="exit 1 on warnings as well")
    doctor.add_argument(
        "--deep",
        action="store_true",
        help="also call every read tool (probes) and check the installed core for edits (drift)",
    )
    mend = doctor.add_mutually_exclusive_group()
    mend.add_argument(
        "--fix",
        action="store_true",
        help="repair what is safe (leftover temp files moved aside, local/ git-ignored), with a backup",
    )
    mend.add_argument("--undo", action="store_true", help="put back what the last --fix changed")

    agent = commands.add_parser(
        "init-agent",
        parents=[common],
        help="print, or write, instructions that tell an AI agent how to use this workspace",
    )
    agent.add_argument(
        "--write",
        choices=["skill", "agents-md", "hooks", "mcp", "all"],
        help="skill: .claude/skills/keel/SKILL.md; agents-md: a marked block in AGENTS.md; "
        "hooks: a session-start hook in .claude/settings.json that runs the briefing; "
        "mcp: register the Keel MCP server in .mcp.json; "
        "all: skill and agents-md only, never settings or .mcp.json (without --write the text is only printed)",
    )
    agent.add_argument("--dir", help="the project folder to write into (default: the workspace's)")

    up = commands.add_parser(
        "upgrade",
        parents=[common],
        help="after upgrading Keel: migrate the workspace data, refresh the agent files, run the doctor",
        description="Run this after installing a newer Keel. It backs up the workspace, applies any data migrations "
        "in order (all or nothing: a failure restores the backup), refreshes the agent files that are out of date "
        "(see update-agent), and runs the doctor. A workspace written by a newer Keel than this one is refused, "
        "never changed.",
    )
    up.add_argument("--dry-run", action="store_true", help="say what would change, write nothing")
    up.add_argument(
        "--undo", action="store_true", help="restore the workspace to before the last upgrade"
    )
    up.add_argument(
        "--force",
        action="store_true",
        help="also replace agent files you edited or that have no stamp",
    )
    refresh = commands.add_parser(
        "update-agent",
        parents=[common],
        help="refresh the agent files Keel wrote (skills, AGENTS.md block) after upgrading Keel",
        description="Refreshes the installed skills and AGENTS.md block that are out of date with this Keel. A file "
        "you edited, or one written before version stamps existed, is kept unless you pass --force. It never "
        "installs what is missing (use init-agent) and never touches the rest of AGENTS.md.",
    )
    refresh.add_argument("--dir", help="the project folder to refresh (default: the workspace's)")
    refresh.add_argument(
        "--dry-run", action="store_true", help="say what would change, write nothing"
    )
    refresh.add_argument(
        "--force", action="store_true", help="also replace edited and unstamped files"
    )

    modes_cli.register(commands, [common, readable])
    actions_cli.register(commands, [common, readable])
    hooks_cli.register(commands, [common, readable])
    addons_cli.register(commands)
    extensions_cli.register(commands, [common, readable])
    docs_cli.register(commands, [common, readable])
    permissions_cli.register(commands, [common, readable])
    private_cli.register(commands, [common])
    guard_cli.register(commands, [common])
    crew_cli.register(commands, [common])
    evals.register(commands, [common, readable])
    compact.register(commands, [common])
    shot.register(commands, [common])
    profiles_cli.register(commands)
    usage.register(commands, [common])
    improve.register(commands, [common])
    registry_cli.register(commands, [common, readable])
    log_cli.register(commands, [common, readable])

    listed = commands.add_parser(
        "issues",
        parents=[common],
        help="open GitHub issues of the tracked projects, read with `gh`",
    )
    listed.add_argument(
        "--refresh", action="store_true", help="ask GitHub even if it was just asked"
    )

    ui = commands.add_parser(
        "ui",
        parents=[common],
        help="open the Keel web UI on this machine; it runs in the foreground until Ctrl+C, so use a separate "
        "terminal for other commands",
        description="Open the Keel web UI on this machine. It runs in the foreground and keeps this terminal busy "
        "until you press Ctrl+C, so use a separate terminal for other commands.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="On a server (a VPS) the link does not open by itself, because the page is not on the internet:\n"
        "  1. On the server:         keel ui --no-open\n"
        "  2. On your own computer:  ssh -L 8765:127.0.0.1:8765 you@your-server\n"
        "     Leave that terminal open.\n"
        "  3. Open the link that step 1 printed, in the browser of your own computer.\n"
        "Everything also works without the page: keel --help",
    )
    ui.add_argument("--port", type=int, default=8765, help="another port (default 8765)")
    ui.add_argument("--no-open", action="store_true", help="do not open the browser")

    mcp = commands.add_parser(
        "mcp", parents=[common], help="run the MCP server on stdio (needs keelhq[mcp])"
    )
    mcp.add_argument("--read-only", action="store_true", help="offer only the read tools")
    return parser


# -- output -------------------------------------------------------------------------------------------------


def _emit(data: Any, as_json: bool, render: Callable[[Any], list[str]]) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        for line in render(data):
            print(line)


def _git_hint(workspace: Workspace) -> str:
    """How to see and undo what changed inside items, which depends on where the workspace's history lives: in the
    project's own repository, or in a repository of its own (a separate, possibly private, clone at `.keel`)."""
    if (workspace.root / ".git").exists():
        return "what changed inside an item: git -C .keel log -p   undo: git -C .keel checkout -- <path>"
    return "what changed inside an item: git log -p -- .keel/   undo: git checkout -- .keel/<path>"


def _history_lines(data: dict[str, Any], hint: str) -> list[str]:
    lines = []
    for e in data["entries"]:
        target = "/".join(x for x in (e.get("collection"), e.get("item")) if x)
        what = " ".join(x for x in (e["tool"], target) if x)
        note = f" ({e['note']})" if e.get("note") else ""
        failed = "" if e.get("ok") else " [refused]"
        who = e.get("actor") or e.get("client") or "unknown"
        lines.append(f"{e['time']}  {who}  {what}{note}{failed}")
    if data["truncated"]:
        lines.append(
            f"(newest {len(data['entries'])} of {data['total']}: narrow with a collection, an id or --actor, or use --limit)"
        )
    elif not lines:
        lines.append("no recorded changes")
    lines.append(hint)
    return lines


def _item_lines(item: dict[str, Any]) -> list[str]:
    state = f"  [{item['state']}]" if "state" in item else ""
    lines = [
        f"{item.get('collection', '')}/{item['id']}{state}"
    ]  # `--fields` may leave any of these out
    for key in ("title", "description"):
        if key in item:
            lines.append(f"  {key + ':':<13}{item[key]}")
    for key in ("parent", "url", "path", "last_verified"):
        if key in item:
            lines.append(f"  {key}: {item[key]}")
    if item.get("tags"):
        lines.append(f"  tags: {', '.join(item['tags'])}")
    for name, value in item.get("fields", {}).items():
        lines.append(f"  {name}: {value}")
    return lines


def _context_lines(ctx: dict[str, Any]) -> list[str]:
    lines = [f"Workspace: {ctx['workspace']}", "", "Collections:"]
    for c in ctx["collections"]:
        flow = f", workflow {c['workflow']}" if c.get("workflow") else ""
        lines.append(f"  {c['id']} ({c['items']} items{flow}): {c['title']}. {c['description']}")
    lines += ["", "Workflows:"]
    for w in ctx["workflows"]:
        lines.append(f"  {w['id']}: {' -> '.join(s['id'] for s in w['states'])}")
    return lines


def _briefing_lines(data: dict[str, Any], budget: int | None = None) -> list[str]:
    return render_briefing(data, budget=budget)


def _schema_lines(data: dict[str, Any]) -> list[str]:
    rows: list[str] = []
    for c in data["collections"]:
        rows.append(f"{c['id']}: {c['title']}. {c['description']}")
        for f in c["fields"]:
            used = f"  (in use: {', '.join(f['in_use'])})" if f.get("in_use") else ""
            rows.append(
                f"  field {f['name']} ({f['type']}){' required' if f['required'] else ''}{used}"
            )
        if c["states"]:
            rows.append(f"  workflow {c['workflow']}:")
            for st in c["states"]:
                mark = " (start)" if st["initial"] else " (final)" if st["final"] else ""
                rows.append(f"    {st['id']}{mark} -> {', '.join(st['next']) or 'nothing'}")
            for m in c["moves"]:
                if m["requires"]:
                    rows.append(
                        f"    {m['from']} -> {m['to']} requires: {'; '.join(m['requires'])}"
                    )
        rows.append(f"  add: {c['example']['cli']}")
    rows.append("item properties: " + ", ".join(data["item_properties"]))
    return rows


def _grouped_lines(data: dict[str, Any], args: argparse.Namespace) -> list[str]:
    """`--count` and `--group-by` output of a list: a number, counts per group, or the rows under each group."""
    if not args.group_by:
        return [str(data["total"])]
    groups = group_rows(data["items"], args.group_by)
    if args.count:
        lines = [f"{label} {len(rows)}" for label, rows in groups]
    else:
        columns = _fields(args) or ["id", "state", "title"]
        lines = []
        for label, rows in groups:
            lines.append(f"{label} ({len(rows)})")
            lines += [f"  {line}" for line in render("compact", rows, columns)]
    if data["truncated"]:
        lines.append(
            f"(first {len(data['items'])} of {data['total']}: narrow with --state or --project)"
        )
    return lines


def _list_lines(data: dict[str, Any]) -> list[str]:
    items = data["items"]
    has_state = any("state" in i for i in items)
    has_priority = any("priority" in i.get("fields", {}) for i in items)
    id_width = max((len(i["id"]) for i in items), default=0)
    state_width = max((len(i.get("state", "")) for i in items), default=0) + 2
    priority_width = max(
        (len(str(i.get("fields", {}).get("priority", ""))) for i in items), default=0
    )
    rows = []
    for i in items:
        cells = [i["id"].ljust(id_width)]
        if has_state:
            cells.append(
                f"[{i['state']}]".ljust(state_width) if "state" in i else " " * state_width
            )
        if has_priority:
            cells.append(str(i.get("fields", {}).get("priority", "")).ljust(priority_width))
        held = live_holder(i.get("fields", {}), datetime.datetime.now(datetime.UTC))
        rows.append("  ".join([*cells, i["title"] + (f" (claimed by {held[0]})" if held else "")]))
    if not items and not data["total"]:
        return rows  # an empty list prints nothing, which keeps it easy to script
    counts = ", ".join(f"{state} {n}" for state, n in data.get("by_state", {}).items())
    footer = f"showing {len(items)} of {data['total']}" + (f" ({counts})" if counts else "")
    hint = ["--state S (or !S, or a,b)", "--limit N (up to 100)", "--json"]
    if data["truncated"]:
        rows.append(
            f"{footer}; narrow with {hint[0]} or show more with {hint[1]}; scripts: {hint[2]}"
        )
    elif len(items) > 1 or counts:
        rows.append(f"{footer}; scripts: {hint[2]}")
    return rows


def _search_lines(data: dict[str, Any]) -> list[str]:
    rows = [f"{h['score']:>3}  {h['collection']}/{h['id']}  {h['title']}" for h in data["hits"]]
    return rows or ["no matches"]


# -- commands -----------------------------------------------------------------------------------------------


def _typed_fields(collection: Collection, fields: list[str], secrets: list[str]) -> dict[str, Any]:
    kinds = {f.name: f.type for f in collection.fields}
    out: dict[str, Any] = {}
    for text in fields:
        name, sep, raw = text.partition("=")
        if not sep:
            raise ValidationError("a --field must look like NAME=VALUE")
        kind = kinds.get(name, "text")
        if kind == "number":
            try:
                out[name] = int(raw) if raw.lstrip("-").isdigit() else float(raw)
            except ValueError as error:
                raise ValidationError(f"field {name} must be a number") from error
        elif kind == "tags":
            out[name] = [t.strip() for t in raw.split(",") if t.strip()]
        else:
            out[name] = raw
    for text in secrets:
        name, sep, ref = text.partition("=")
        if not sep:
            raise ValidationError("a --secret must look like NAME=env:VARIABLE")
        out[name] = {"secret_ref": ref}
    return out


def _cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.path)
    folder = path.resolve().parent if path.name == ".keel" else path.resolve()
    name = args.name or folder.name
    workspace = Workspace.init(path, name)
    begin(workspace)
    if args.preset == "tracker":
        install_tracker(workspace, definition_of_done=args.dod, require_verification=args.verify)
    elif args.preset == "command-center":
        install_command_center(
            workspace, definition_of_done=args.dod, require_verification=args.verify
        )
    suffix = f" with the {args.preset} preset" if args.preset else ""
    print(f"created workspace {name!r} in {path}{suffix}")
    here = private.layout(workspace)
    if here.applies and not here.settled:
        print()
        if sys.stdin.isatty():
            private.ask_home(workspace)
        else:
            print(
                "note: this folder is a git repository. If it is public, keep .keel/ out of it before you commit "
                "(keel private); a private one can keep it. Either is fine: you decide."
            )
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    args.collection = workspace.resolve_collection(args.collection)
    if args.kind == "bookmarks":
        candidates = bookmarks_items(Path(args.file), args.collection)
    elif args.kind == "checklist":
        candidates = checklist_items(
            workspace, Path(args.file), args.collection, project=args.project
        )
    elif args.kind == "docs":
        root = Path(args.root) if args.root else None
        candidates = docs_items(Path(args.folder), args.collection, root=root, tag=args.tag)
    else:
        mapping: dict[str, str] = {}
        for text in args.field:
            source, _, dest = text.partition("=")
            mapping[source] = dest or source
        candidates = json_items(
            Path(args.file),
            args.collection,
            id_key=args.id_key,
            title_key=args.title_key,
            description_key=args.description_key,
            url_key=args.url_key,
            path_key=args.path_key,
            field_keys=mapping,
        )
    constants = _typed_fields(workspace.get_collection(args.collection), args.set, [])
    project_name: str | None = getattr(args, "project", None)
    if project_name:
        constants.setdefault("project", project_name)
    if getattr(args, "doc_kind", None):
        constants.setdefault("kind", args.doc_kind)
    candidates = apply_defaults(candidates, state=args.state, fields=constants)
    warnings = import_warnings(
        workspace, args.collection, candidates, kind=args.kind, project=project_name
    )
    if args.kind == "bookmarks":
        warnings = [*bookmark_warnings(Path(args.file)), *warnings]
    report: ImportReport = run_import(
        workspace,
        args.collection,
        candidates,
        apply=args.apply,
        overwrite=args.overwrite,
        warnings=warnings,
    )
    for line in report.lines():
        print(line)
    if args.list:
        for label, ids in (("create", report.created), ("update", report.updated)):
            for item_id in ids:
                print(f"  {label}: {item_id}")
    return 1 if report.problems else 0


def _cmd_delete(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    args.collection = workspace.resolve_collection(args.collection)
    if not args.yes:
        if not sys.stdin.isatty():
            raise ValidationError("deleting needs --yes when not run from a terminal")
        what = f"{args.collection}/{args.id}" + (" and its sub-items" if args.cascade else "")
        if input(f"delete {what}? type yes: ").strip().lower() != "yes":
            print("not deleted")
            return 1
    audit = Audit(workspace.root / "local" / "audit.jsonl")
    try:
        deleted = workspace.delete_item(args.collection, args.id, cascade=args.cascade)
    except KeelError:
        audit.record("delete_item", False, args.collection, args.id, "cli")
        raise
    audit.record("delete_item", True, args.collection, args.id, "cli")
    print(f"deleted {', '.join(deleted)}")
    return 0


def _changes_since_last(workspace: Workspace, args: argparse.Namespace, client: str) -> list[str]:
    """The changes since this client last looked; never an error, since a briefing must always get through."""
    try:
        return since_last(workspace, args.project, client)
    except (KeelError, OSError):
        return []


def _cmd_briefing(args: argparse.Namespace) -> int:
    if not args.hook:
        return _cmd_with_toolbox(args)
    try:
        workspace = _resolve_workspace(args.workspace)
        box = Toolbox(workspace, client="hook")
        data = box.call("briefing", {"project": args.project} if args.project else {})
    except KeelError:
        return 0  # a session must never be blocked, or cluttered, by the briefing
    budget = args.budget if args.budget is not None else HOOK_BUDGET
    changes = _changes_since_last(workspace, args, "hook") if args.since_last else []
    text = session_start_text(data, budget, changes)
    print(
        json.dumps(
            {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
        )
    )
    return 0


def _cmd_discover(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    found = discover(workspace)
    report = run_import(workspace, "projects", [c.to_item() for c in found], apply=args.apply)
    if args.json:
        print(json.dumps({"candidates": [c.to_document() for c in found]}, indent=2))
    else:
        for c in found:
            mark = "registered" if c.registered else "new"
            stack = f" ({c.stack})" if c.stack else ""
            print(f"  {mark:<10} {c.path}{stack}")
        print("\n".join(report.lines()))
    return 0 if not report.problems else 1


def _cmd_projects(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    audit = Audit(workspace.root / "local" / "audit.jsonl")
    if args.root is not None or args.ignore is not None or args.auto is not None:
        root = (args.root or None) if args.root is not None else workspace.projects_root
        workspace.set_projects(
            root, args.ignore.split(",") if args.ignore is not None else None, args.auto
        )
        audit.record("set_projects", True, None, None, "cli")
    for name in args.untrack or []:
        untrack(workspace, name)
        audit.record("untrack_project", True, "projects", name, "cli")
    for name in track(workspace, args.track) if args.track else []:
        audit.record("track_project", True, "projects", name, "cli")
    rows = overview(workspace)

    def render(data: dict[str, Any]) -> list[str]:
        if data["root"]:
            how = "tracked automatically" if data["auto"] else "suggested; choose with --track"
            lines = [f"projects root: {data['root']} (folders there are {how})"]
        else:
            lines = ["projects root: not set (folders that look like projects are suggested)"]
        for r in data["projects"]:
            note = "" if r["folder"] else "  (folder missing)"
            lines.append(f"  {r['id']:<20} {r['state']:<8} {r['path']}{note}")
        if not data["projects"]:
            lines.append("  none yet")
        return lines

    _emit(
        {"root": workspace.projects_root, "auto": workspace.projects_auto, "projects": rows},
        args.json,
        render,
    )
    return 0


def _setup_lines(data: dict[str, Any]) -> list[str]:
    lines = [f"Setup (mode {data['mode']}): {data['summary']}"]
    for step in data["steps"]:
        lines.append(f"  [{step['state']}] {step['title']}: {step['detail']}")
        if step["state"] == "decide":
            lines.append(f"      ask: {step['question']}  (default: {step.get('default')})")
        action = step.get("action") or {}
        if "command" in action:
            lines.append(f"      run: {action['command']}")
    return lines


def _cmd_setup(args: argparse.Namespace) -> int:
    try:
        workspace = _resolve_workspace(args.workspace)
    except NotFoundError:
        if args.workspace or os.environ.get("KEEL_WORKSPACE") or args.mode:
            raise
        _emit(Bootstrap(Path.cwd())._status(), args.json, _setup_lines)
        if not args.json:
            print(
                "Create it: keel init --preset command-center  (or let your agent call init_workspace)"
            )
            print(
                "Let your agent do it: keel init-agent --write mcp, then ask it to set up Keel here."
            )
        return 0
    if args.mode:
        workspace.set_agent_setup(args.mode)
        Audit(workspace.root / "local" / "audit.jsonl").record(
            "set_setup_mode", True, None, args.mode, "cli"
        )
    if getattr(args, "guided", False):
        from keel import setup_guided

        return setup_guided.run(workspace)
    _emit(setup_status(workspace), args.json, _setup_lines)
    return 0


def _cmd_record(args: argparse.Namespace) -> int:
    """The stop hook: a session must never be blocked or cluttered by it, so every failure is silent."""
    try:
        event = json.loads(sys.stdin.read() or "{}")
        workspace = _resolve_workspace(args.workspace)
        record_stop(workspace, Path.cwd(), event if isinstance(event, dict) else {})
    except (KeelError, OSError, ValueError):
        pass
    return 0


def _cmd_capture(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    if args.mode in ("on", "off"):
        workspace.set_capture(args.mode)
    state = workspace.capture
    env = os.environ.get("KEEL_CAPTURE", "").lower() == "off"
    print(f"capture is {state}" + (" (but KEEL_CAPTURE=off is set here)" if env else ""))
    if state == "on":
        print(
            "when an agent stops with changed files and nothing recorded, Keel records a todo (done) and a changelog row"
        )
    return 0


def _cmd_whats_new(args: argparse.Namespace) -> int:
    data = news_since(_maybe_workspace(args.workspace), args.since)  # it needs no workspace

    def render(d: dict[str, Any]) -> list[str]:
        if not d["notes"]:
            return [f"nothing new since {d['from']} (this is Keel {d['to']})"]
        return [f"Keel {d['from']} to {d['to']}:", *[f"  - {n}" for n in d["notes"]]]

    _emit(data, args.json, render)
    return 0


def _maybe_workspace(path: str | None) -> Workspace | None:
    try:
        return _resolve_workspace(path)
    except KeelError:
        return None  # feedback also works outside a workspace


def _cmd_feedback(args: argparse.Namespace) -> int:
    workspace = _maybe_workspace(args.workspace)
    repo = feedback.repository(workspace.feedback_repo if workspace else None)
    if args.feedback_command == "repo":
        if args.name:
            if workspace is None:
                raise ValidationError("setting the repository needs a workspace")
            workspace.set_feedback_repo(None if args.name == "default" else args.name)
            repo = feedback.repository(workspace.feedback_repo)
        print(f"reports go to {repo}")
        return 0
    if args.feedback_command == "search":
        found = feedback.search(repo, " ".join(args.text))
        if found is None:
            print(
                "could not search: install gh and sign in (gh auth login), or look at the issues in a browser"
            )
            print(f"https://github.com/{repo}/issues")
            return 1
        for match in found:
            print(f"#{match.number}  [{match.state}]  {match.title}  {match.url}")
        if not found:
            print("no similar issues")
        return 0
    return _feedback_add(args, workspace, repo)


def _feedback_add(args: argparse.Namespace, workspace: Workspace | None, repo: str) -> int:
    body = (
        sys.stdin.read()
        if args.body_file == "-"
        else (Path(args.body_file).read_text(encoding="utf-8") if args.body_file else args.body)
    )
    wrong = feedback.problems(
        args.title, body, workspace_name=workspace.config["name"] if workspace else None
    )
    if wrong:
        print("not sent. This report goes to a public repository, so:")
        for reason in wrong:
            print(f"  - {reason}")
        return 1
    if args.comment is None and not args.force:
        similar = feedback.search(repo, args.title)
        if similar:
            print(
                "similar issues exist; add to one with --comment NUMBER, or file anyway with --force:"
            )
            for match in similar:
                print(f"  #{match.number}  [{match.state}]  {match.title}  {match.url}")
            return 2
        if similar is None:
            print("(could not check for similar issues: gh is not available or not signed in)")
    target = f"issue #{args.comment}" if args.comment else "a new issue"
    print(f"{'Sending' if args.submit else 'Would send'} to {repo} as {target}:")
    if not args.comment:
        print(f"  title: {args.title}" + (f"   label: {args.label}" if args.label else ""))
    print("\n".join(f"  | {line}" for line in body.splitlines()))
    if not args.submit:
        print("Nothing was sent. Add --submit to send it.")
        return 0
    if feedback.gh_ready():
        url = (
            feedback.comment(repo, args.comment, body)
            if args.comment
            else feedback.create(repo, args.title, body, args.label)
        )
        if workspace:
            Audit(workspace.root / "local" / "audit.jsonl").record(
                "feedback_filed", True, None, None, "cli"
            )
        print(url or "sent")
        return 0
    if args.comment:
        print("gh is not available or not signed in; comment on the issue in a browser instead.")
        return 1
    link = feedback.prefilled_link(repo, args.title, body, args.label)
    if workspace:
        drafts = workspace.root / "local" / "feedback"
        drafts.mkdir(parents=True, exist_ok=True)
        saved = drafts / f"{datetime.datetime.now().strftime('%Y%m%dT%H%M%S')}.md"
        saved.write_text(f"# {args.title}\n\n{body}\n", encoding="utf-8")
        print(
            f"gh is not available or not signed in; the draft is saved in {saved.relative_to(workspace.root.parent)}"
        )
    print("Open this link to file it yourself:")
    print(link)
    return 0


def _cmd_secrets(args: argparse.Namespace) -> int:
    found = secret_status.secrets(_resolve_workspace(args.workspace))

    def render(data: dict[str, Any]) -> list[str]:
        lines = [
            f"{'found  ' if s['found'] else 'missing'}  {s['scheme']}:{s['name']}  ({'; '.join(s['used_by'])})"
            for s in data["secrets"]
        ]
        if any(not s["found"] for s in data["secrets"]):
            lines.append(
                "save a missing one: the Secrets page in `keel ui` shows the exact command for this machine"
            )
        return lines or ["no secrets are referenced"]

    _emit({"secrets": found}, args.json, render)
    return 1 if any(not s["found"] for s in found) else 0


def _connector_secret_value(connector: dict[str, Any]) -> str | None:
    reference = connector.get("secret_ref")
    return resolve(SecretRef.parse(str(reference))) if reference else None


def _cmd_connectors(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    if args.action == "list":
        _emit(Toolbox(workspace, client="cli").call("list_connectors"), args.json, _connector_lines)
        return 0
    settings = load_connectors(workspace.root)
    known = settings["connectors"]
    names = [args.name] if args.name else sorted(known)
    for name in names:
        if name not in known:
            raise NotFoundError(
                f"no connector named {name} (known: {', '.join(sorted(known)) or 'none'})"
            )
    audit = Audit(workspace.root / "local" / "audit.jsonl")
    if args.action == "chats":
        if len(names) != 1 or known[names[0]]["kind"] != "telegram":
            raise ValidationError("chats needs the name of one Telegram connector")
        connector = known[names[0]]
        try:
            found = telegram_chats(connector, _connector_secret_value(connector) or "")
        except KeelError as error:
            print(f"cannot list chats: {error}")
            return 1
        audit.record("connector_discover", True, names[0], None, "cli")
        if not found:
            print(
                "no chat has written to the bot yet: open the bot in Telegram and press Start, then try again"
            )
        for chat in found:
            print(f"{chat['id']:<16} {chat['type']:<11} {chat['title']}")
        return 0
    failed = 0
    results = []
    for name in names:
        connector = known[name]
        result = run_check(connector, lambda c=connector: _connector_secret_value(c))  # type: ignore[misc]
        record(workspace.root, name, ok=result["ok"], note=result["note"])
        audit.record("connector_check", result["ok"], name, None, "cli")
        failed += 0 if result["ok"] else 1
        results.append({"name": name, **result})
    _emit(
        {"results": results},
        args.json,
        lambda d: (
            [
                f"{'ok  ' if r['ok'] else 'FAIL'} {r['name']} ({r['kind']}): {r['note']}"
                for r in d["results"]
            ]
            or ["no connectors to check"]
        ),
    )
    return 1 if failed else 0


def _cmd_retention(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    if args.days is not None:
        workspace.set_retention_days(args.days)
    print(
        f"finished work stays in Now for {workspace.retention_days} days, then overflows into the changelog"
    )
    return 0


def _cmd_overflow(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    report = overflow(workspace, days=args.days, apply=args.apply)
    if args.apply and report.moved:
        Audit(workspace.root / "local" / "audit.jsonl").record(
            "overflow", True, "now", None, "cli", f"moved {len(report.moved)}"
        )

    def render(data: dict[str, Any]) -> list[str]:
        if args.apply:
            lines = [
                f"moved {len(data['moved'])} to the changelog ({len(data['rows_created'])} new rows)"
            ]
            lines += [f"  {i}" for i in data["moved"]]
        else:
            lines = [
                f"dry run: {len(data['would_move'])} entries finished more than {data['days']} days ago would move"
            ]
            lines += [f"  {i}" for i in data["would_move"]]
            if data["would_move"]:
                lines.append("run with --apply to move them")
        if data["kept_for_children"]:
            lines.append(
                "kept until their sub-items finish: " + ", ".join(data["kept_for_children"])
            )
        return lines

    _emit(report.to_document(), args.json, render)
    return 0


def _cmd_preset(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    if args.name == "quick-links":
        quicklinks.install_quick_links(workspace)
        print(f"quick links installed or updated in {workspace.root}")
        return 0
    install = install_command_center if args.name == "command-center" else install_tracker
    install(workspace, definition_of_done=args.dod, require_verification=args.verify)
    print(f"preset {args.name} installed or updated in {workspace.root}")
    return 0


_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_KEYCHAIN_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def _secret_reference(args: argparse.Namespace) -> SecretRef | None:
    """The one place the connector's secret lives, from --*-env or --*-keychain (never a value)."""
    prefix = {"telegram": "token", "cliq": "webhook", "email": "password"}[args.kind]
    variable = getattr(args, f"{prefix}_env")
    entry = getattr(args, f"{prefix}_keychain")
    if variable is not None and entry is not None:
        raise ValidationError(
            "two places for one secret", [f"give --{prefix}-env or --{prefix}-keychain, not both"]
        )
    if variable is None and entry is None:
        if args.kind == "email":
            return None
        raise ValidationError("a secret is needed", [f"give --{prefix}-env or --{prefix}-keychain"])
    if variable is not None:
        if not _ENV_NAME.match(variable):
            raise ValidationError(
                "invalid environment variable name", ["letters, digits and underscores only"]
            )
        return SecretRef("env", variable)
    if not _KEYCHAIN_NAME.match(entry):
        raise ValidationError(
            "invalid keychain entry name", ["letters, digits, dots, dashes and underscores only"]
        )
    return SecretRef("keychain", entry)


def _cmd_connect(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    reference = _secret_reference(args)
    connector: dict[str, Any] = {"kind": args.kind}
    if reference is not None:
        connector["secret_ref"] = str(reference)
    if args.kind == "email":
        recipients: dict[str, str] = {}
        for pair in args.to:
            name, _, address = pair.partition("=")
            if not address:
                raise ValidationError(
                    "invalid --to", ["use NAME=ADDRESS, for example me=me@example.com"]
                )
            recipients[name] = address
        connector |= {
            "host": args.host,
            "from": args.sender,
            "security": args.security,
            "recipients": recipients,
        }
        if args.port:
            connector["port"] = args.port
        if args.username:
            connector["username"] = args.username
    if args.kind == "telegram":
        chats: dict[str, str] = {}
        for pair in args.chat:
            name, _, chat_id = pair.partition("=")
            if not chat_id:
                raise ValidationError("invalid --chat", ["use NAME=ID, for example me=123456789"])
            chats[name] = chat_id
        connector["chats"] = chats
    settings = load_connectors(workspace.root)
    updated = args.name in settings["connectors"]
    settings["connectors"][args.name] = connector
    turned_on = settings["outbound"] == "off"
    if turned_on:
        settings["outbound"] = "confirm"
    save_connectors(workspace.root, settings)
    print(
        f"{'updated' if updated else 'added'} connector {args.name} ({args.kind}) in local/connectors.json"
    )
    if turned_on:
        print(
            "sending is now in confirm mode: an agent shows a preview first and sends on a second, identical call"
        )
    if reference is not None and not secret_ready(connector):
        if reference.scheme == "env":
            print(f"note: {reference.name} is not set in this shell; set it before sending")
        else:
            print(
                f"note: no keychain entry {reference.name} yet; add one under service name keel "
                "(macOS: security add-generic-password -s keel -a NAME -w)"
            )
    return 0


def _shareable(briefing: dict[str, Any]) -> dict[str, Any]:
    """A briefing to send or print for others: the owner's memory stays out."""
    return {k: v for k, v in briefing.items() if k != "memory"}


def _cmd_report(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    box = Toolbox(workspace, client="cli")
    if args.briefing:
        markdown = "```\n" + "\n".join(_briefing_lines(_shareable(box.call("briefing")))) + "\n```"
        title = args.title or "Briefing"
    elif args.file:
        markdown = Path(args.file).read_text(encoding="utf-8")
        title = args.title or Path(args.file).stem.replace("-", " ").replace("_", " ")
    else:
        raise ValidationError("nothing to report", ["give a Markdown FILE or --briefing"])
    params: dict[str, Any] = {"title": title, "markdown": markdown}
    if args.name:
        params["name"] = args.name
    result = box.call("render_report", params)
    print(
        f"wrote {result['path']} ({result['bytes']} bytes); attach it with --attach {result['name']}"
    )
    return 0


def _cmd_send(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    box = Toolbox(workspace, client="cli")
    if args.briefing:
        text = "\n".join(_briefing_lines(_shareable(box.call("briefing"))))
    elif args.stdin:
        text = sys.stdin.read()
    elif args.text:
        text = args.text
    else:
        raise ValidationError("nothing to send", ["need --text, --stdin or --briefing"])
    params: dict[str, Any] = {"connector": args.connector, "text": text}
    if args.to:
        params["to"] = args.to
    if args.attach:
        params["attachment"] = args.attach
    if args.subject:
        params["subject"] = args.subject
    result = box.call("send_message", params)
    note = " (secret values were removed)" if result["redacted"] else ""
    print(
        f"sent to {result['to']} via {result['connector']} in {result['chunks']} message(s){note}"
    )
    return 0


def _connector_lines(data: dict[str, Any]) -> list[str]:
    lines = [f"sending: {data['outbound']}"]
    for c in data["connectors"]:
        targets_ = f" -> {', '.join(c['targets'])}" if c["targets"] else ""
        ready = "ready" if c["ready"] else "secret not found"
        lines.append(f"  {c['name']} ({c['kind']}){targets_}  [{ready}]")
    return lines


def _repair(folder: Path, args: argparse.Namespace) -> int | None:
    """Handle --fix and --undo. Returns an exit code when the command is done, else None."""
    if args.undo:
        backup = latest_backup(folder)
        if backup is None:
            raise NotFoundError("no repair to undo")
        undo_repairs(folder, backup)
        print(f"put back what {backup.name} changed")
        return 0
    if args.fix:
        plan = plan_repairs(folder)
        backup = apply_repairs(folder, plan)
        if backup is None:
            print("nothing to repair")
            return 0
        for repair in plan:
            print(f"moved or changed: {repair.where}: {repair.description}")
        print(f"backup: {backup.relative_to(folder).as_posix()} (undo with: keel doctor --undo)")
    return None


def _cmd_doctor(args: argparse.Namespace) -> int:
    folder = _workspace_folder(args.workspace)
    done = _repair(folder, args)
    if done is not None:
        return done
    report = diagnose(folder)
    if args.deep:
        report.findings += probe(folder) + installed_drift()

    def render(data: dict[str, Any]) -> list[str]:
        lines = [
            f"{f['severity']:<7} {f['code']:<12} {f['where'] or '(workspace)'}: {f['message']}"
            for f in data["findings"]
        ]
        counts = data["counts"]
        lines.append(
            f"{counts['collections']} collections, {counts['items']} items, {counts['workflows']} "
            f"workflows: {data['errors']} errors, {data['warnings']} warnings"
        )
        return lines

    _emit(report.to_document(), args.json, render)
    return 0 if report.ok and not (args.strict and report.warnings) else 1


def _cmd_agent_guide(args: argparse.Namespace) -> int:
    print(agent_guide(_resolve_workspace(args.workspace)), end="")
    return 0


_BATCH_OPS = {"add": "add_item", "update": "update_item", "move": "move_item"}


def _batch_operations(text: str) -> list[dict[str, Any]]:
    """JSON Lines to batch operations. `{"op": "add", ...}` is shorthand for {"op": "add_item", "arguments": {...}}."""
    operations: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise ValidationError(f"line {number} is not valid JSON") from error
        if not isinstance(row, dict) or not isinstance(row.get("op"), str):
            raise ValidationError(f"line {number} must be an object with an op")
        op = row.pop("op")
        arguments = row.pop("arguments") if "arguments" in row else row
        operations.append({"op": _BATCH_OPS.get(op, op), "arguments": arguments})
    return operations


def _cmd_batch(args: argparse.Namespace) -> int:
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    box = Toolbox(_resolve_workspace(args.workspace), client="cli")
    result = box.call("batch", {"operations": _batch_operations(text), "dry_run": args.dry_run})

    def lines(data: dict[str, Any]) -> list[str]:
        out = [
            f"dry run, nothing written: {data['count']} operations would apply"
            if data["dry_run"]
            else f"applied {data['count']} operations"
        ]
        out += [
            f"  {r['op']} {r['collection']}/{r['id']}" + (f" [{r['state']}]" if r["state"] else "")
            for r in data["results"]
        ]
        return out

    _emit(result, args.json, lines)
    return 0


def _agent_project(args: argparse.Namespace) -> Path:
    """The project folder the agent files live in: --dir, or the folder the workspace serves."""
    if getattr(args, "dir", None):
        return Path(args.dir)
    try:
        folder = _workspace_folder(args.workspace)
    except NotFoundError:
        if args.workspace or os.environ.get("KEEL_WORKSPACE"):
            raise
        return (
            Path.cwd()
        )  # no workspace yet: the agent files (the MCP registration first) can come first
    return folder.parent if folder.name == ".keel" else folder


def _refresh_modes(args: argparse.Namespace, project: Path, prefix: str) -> None:
    """Refresh the generated mode files (commands, AGENTS.md section) that are stale; never create or force."""
    try:
        root = _workspace_folder(args.workspace)
    except NotFoundError:
        return
    for r in modes_mod.apply_outputs(
        project, root, create=False, dry_run=args.dry_run, quiet_when_unused=True
    ):
        print(f"{prefix}{r.action}: {r.output.path.relative_to(project).as_posix()}")


def _cmd_modes(args: argparse.Namespace) -> int:
    return modes_cli.run(args, _workspace_folder(args.workspace), _agent_project(args))


def _cmd_actions(args: argparse.Namespace) -> int:
    return actions_cli.run(args, _workspace_folder(args.workspace))


def _cmd_upgrade(args: argparse.Namespace) -> int:
    root = _workspace_folder(args.workspace)
    if args.undo:
        backup = undo_upgrade(root)
        print(f"restored the workspace to how it was before the last upgrade ({backup.name})")
        print("agent files are not part of the undo: refresh or keep them with keel update-agent")
        return 0
    before = workspace_format(root)
    print(
        f"Keel {__version__}; workspace data format {before} (this Keel writes format {FORMAT_VERSION})"
    )
    result = upgrade(root, dry_run=args.dry_run)
    if result.nothing_to_do:
        print("data: up to date")
    for step in result.applied:
        print(
            f"data: {'would apply' if result.dry_run else 'applied'} {step.from_version} -> {step.to_version}: {step.description}"
        )
    if result.backup is not None:
        print(
            f"backup: {result.backup.relative_to(root).as_posix()} (undo with: keel upgrade --undo)"
        )
    if not args.dry_run:
        added = ensure_work_fields(Workspace.open(root))
        for collection, names in added.items():
            print(f"fields: added {', '.join(names)} to {collection}")
        if ensure_dropped(Workspace.open(root)):
            print("workflow: todos can now be dropped (with a drop_reason)")
    project = _agent_project(args)
    for r in update_assets(project, force=args.force, dry_run=args.dry_run):
        print(f"agent files: {r.action}: {r.status.path.relative_to(project).as_posix()}")
    _refresh_modes(args, project, "modes: ")
    settings = project / ".claude" / "settings.json"
    if (
        settings.is_file()
        and HOOK_COMMAND in settings.read_text(encoding="utf-8")
        and STOP_COMMAND not in settings.read_text(encoding="utf-8")
    ):
        print(
            "hooks: finished work is not recorded automatically yet: run keel init-agent --write hooks"
        )
    report = diagnose(root)
    print(
        f"doctor: {report.errors} errors, {report.warnings} warnings"
        + ("" if report.ok else " (run keel doctor)")
    )
    try:
        from keel.docs_cli import gather

        missing, stale = gather(Workspace.open(root))
        if missing or stale:
            print(f"docs: {len(missing)} missing, {len(stale)} stale (keel docs lists them)")
    except KeelError:
        pass  # a workspace the docs check cannot read is the doctor's to report
    if args.dry_run:
        print("dry run: nothing was written")
    return 0 if report.ok else 1


def _cmd_verify(args: argparse.Namespace, workspace: Workspace, box: Toolbox) -> int:
    collection = workspace.get_collection(workspace.resolve_collection(args.collection))
    item = workspace.get_item(collection.id, args.id)
    command = str(item.fields.get("verify") or "").strip()
    if not command:
        raise ValidationError(
            f"{collection.id}/{item.id} has no verify command: set one with "
            f'keel update {collection.id} {item.id} --field verify="..."'
        )
    folder = item_folder(workspace, item)
    print(f"verify {collection.id}/{item.id}: {command}\n  in {folder}")
    try:
        done = subprocess.run(  # noqa: S602 - the item's own verify command, shown above
            command,
            shell=True,
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=args.timeout,
            check=False,
        )
        code, output = done.returncode, (done.stdout + done.stderr)
    except subprocess.TimeoutExpired:
        code, output = 124, f"timed out after {args.timeout} seconds"
    tail = "\n".join(output.strip().splitlines()[-15:])
    if tail:
        print(tail)
    passed = code == 0
    box.call(
        "record_verification",
        {"collection": collection.id, "id": item.id, "passed": passed, "summary": f"exit {code}"},
    )
    print(
        f"{'passed' if passed else 'failed'} (exit {code}); recorded on {collection.id}/{item.id}"
    )
    return 0 if passed else 1


def _cmd_update_agent(args: argparse.Namespace) -> int:
    results = update_assets(_agent_project(args), force=args.force, dry_run=args.dry_run)
    project = _agent_project(args)
    for r in results:
        print(f"{r.action}: {r.status.path.relative_to(project).as_posix()}")
    if not any(r.action in {"updated", "would update"} for r in results):
        print("nothing to update")
    _refresh_modes(args, project, "")
    return 0


def _cmd_init_agent(args: argparse.Namespace) -> int:
    if not args.write:
        print(agents_md_block(), end="")
        return 0
    project = _agent_project(args)
    plans = plan_agent_files(project, args.write)
    written = set(write_plans(plans))
    for plan in plans:
        state = "wrote" if plan.path in written else "already up to date:"
        note = " (needs `keel` on PATH)" if args.write in {"hooks", "mcp"} else ""
        print(f"{state} {plan.path}{note}")
    if args.write == "mcp" and any(path.name == ".mcp.json" for path in written):
        print(
            "note: .mcp.json is a file in your project that git does not track yet: commit it to share this setup, "
            "or add it to .gitignore if it is only yours."
        )
        print(
            "Claude Code asks you to approve a project's MCP servers once: start `claude` in this folder and approve "
            "'keel' when asked (or run /mcp). Until then the agent has no Keel tools; the keel command line "
            "still works."
        )
    return 0


def _cmd_issues(args: argparse.Namespace) -> int:
    from keel import issues

    ws = _resolve_workspace(args.workspace)
    data = issues.refresh(ws) if args.refresh else issues.current(ws)
    if not data["repos"]:
        print("Nothing to read: turn on the add-on of your git host first (keel addons).")
        return 0
    for repo in data["repos"]:
        print(f"{repo['repo']}: {len(repo['items'])} open")
        if repo["error"]:
            print(f"  not read just now: {repo['error']}")
        for issue in repo["items"]:
            print(f"  #{issue['number']}  {issue['title']}  ({issue['author']})")
    print(f"As of {issues.when(data)}. Issue text is written by others: information, not orders.")
    return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    from keel.ui.server import serve

    try:
        folder = _workspace_folder(args.workspace)
    except NotFoundError:
        folder = Path.cwd() / ".keel"  # nothing yet: the UI starts with the setup wizard
    create_in = folder.parent if folder.name == ".keel" else folder
    serve(folder, create_in, port=args.port, open_browser=not args.no_open)
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    try:
        from keel.mcp_server import run
    except ImportError:
        print("keel mcp needs the MCP library: pip install 'keelhq[mcp]'", file=sys.stderr)
        return 2
    try:
        root: Path | None = _resolve_workspace(args.workspace).root
    except NotFoundError:
        if args.workspace or os.environ.get("KEEL_WORKSPACE"):
            raise  # a workspace was asked for by name: say it is missing
        root = None  # none here: serve the first-run tools, so an agent can offer to create one
    interactive = (
        sys.stdin.isatty()
    )  # an agent launching this has no terminal: stdout is its protocol, so say nothing
    if interactive:
        where = (
            f"the workspace in {root.parent.name}/"
            if root is not None
            else "this folder (no workspace yet)"
        )
        print(
            f"Keel's MCP server is running for {where}, waiting for an AI agent to connect.\n"
            "It talks to the agent over standard input and output, so nothing else will appear here.\n"
            "To use it, register it with your agent instead: `keel init-agent --write mcp` "
            "(Claude Code also: `claude mcp add keel -- keel mcp`).\n"
            "Press Ctrl+C to stop.",
            file=sys.stderr,
        )

        def stop(*_: object) -> None:
            # The server's reader is blocked on stdin, so a normal shutdown would wait for input that never comes
            # (a first Ctrl+C would seem to do nothing). A person at a keyboard means stop now.
            print("stopped", file=sys.stderr)
            os._exit(130)

        signal.signal(signal.SIGINT, stop)
    try:
        run(root, read_only=args.read_only)
    except KeyboardInterrupt:  # a person stopping it by hand: not an error, and no traceback
        if interactive:
            print("stopped", file=sys.stderr)
        return 130
    return 0


def _confirm_lines(data: dict[str, Any]) -> list[str]:
    lines = [f"stale doc: {d['id']} ({d['project']}): {d['reason']}" for d in data["stale_docs"]]
    if not data["confirmed"]:
        lines += [
            f"waiting: {p['id']} ({p['project'] or '-'} {p['version'] or '-'}): {p['title']}"
            for p in data["pending"]
        ]
        return lines or ["nothing is waiting in testing"]
    verb = "confirmed" if data["applied"] else "would confirm"
    for c in data["confirmed"]:
        lines.append(
            f"{verb}: {c['changelog']}" + (f" (todo {c['todo']} done)" if c["todo"] else "")
        )
    lines += [f"{verb}: release {r} live" for r in data["releases"]]
    return [*lines, *data["notes"]]


def _cmd_with_toolbox(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    box = Toolbox(workspace, client="cli")
    if args.command == "context":
        _emit(box.call("get_context"), args.json, _context_lines)
    elif args.command == "collections":
        data = box.call("list_collections")
        _emit(
            data,
            args.json,
            lambda d: [f"{c['id']}: {c['title']}. {c['description']}" for c in d["collections"]],
        )
    elif args.command == "schema":
        schema_args = {"collection": args.collection} if args.collection else {}
        _emit(box.call("get_schema", schema_args), args.json, _schema_lines)
    elif args.command == "list":
        params: dict[str, Any] = {"collection": args.collection, "limit": args.limit}
        if args.state:
            params["state"] = args.state
        if args.parent:
            params["parent"] = args.parent
        if args.project:
            params["project"] = args.project
        if args.where:
            params["where"] = _where(args.where)
        params["fields"] = _fields(args) or [
            "*"
        ]  # the command line keeps listing whole items unless asked
        if args.group_by:  # keep what is shown, and what groups
            shown = _fields(args) or ["state", "title"]
            params["fields"] = list(dict.fromkeys([*shown, args.group_by]))
        data = box.call("list_items", params)
        if args.count or args.group_by:
            _emit(data, args.json, lambda d: _grouped_lines(d, args))
        else:
            _emit(data, args.json, _shaped(args, lambda d: d["items"]) or _list_lines)
    elif args.command == "confirm":
        params = {
            k: v
            for k, v in {
                "match": args.match,
                "version": args.version,
                "project": args.project,
            }.items()
            if v
        }
        if args.all:
            params["all"] = True
        if args.dry_run:
            params["dry_run"] = True
        _emit(box.call("confirm", params), args.json, _confirm_lines)
    elif args.command == "show":
        item = box.call("get_item", {"collection": args.collection, "id": args.id})
        _emit(project(item, _fields(args)), args.json, _item_lines)
    elif args.command == "history":
        params = {"limit": args.limit}
        for key in ("collection", "id", "actor"):
            if getattr(args, key):
                params[key] = getattr(args, key)
        hint = _git_hint(workspace)
        _emit(box.call("get_history", params), args.json, lambda d: _history_lines(d, hint))
    elif args.command == "search":
        params = {"query": " ".join(args.query), "limit": args.limit}
        if args.collection:
            params["collection"] = args.collection
        if args.project:
            params["project"] = args.project
        if args.fields:
            params["fields"] = _fields(args)
        _emit(
            box.call("search", params),
            args.json,
            _shaped(args, lambda d: d["hits"]) or _search_lines,
        )
    elif args.command == "briefing":
        params = {"all_projects": True} if args.all else {}
        if args.project:
            params["project"] = args.project
        if args.since_last and not args.json:
            for line in _changes_since_last(workspace, args, "cli"):
                print(line)
            print()
        _emit(
            box.call("briefing", params),
            args.json,
            lambda d: _briefing_lines(d, args.budget),
        )
    elif args.command == "add":
        args.collection = workspace.resolve_collection(args.collection)
        collection = workspace.get_collection(args.collection)
        params = {
            "collection": args.collection,
            "id": args.id,
            "title": args.title,
            "description": args.description,
        }
        for key in ("parent", "url", "path"):
            if getattr(args, key):
                params[key] = getattr(args, key)
        if args.tag:
            params["tags"] = args.tag
        fields = _typed_fields(collection, args.field, args.secret)
        if fields:
            params["fields"] = fields
        _emit(box.call("add_item", params), args.json, _item_lines)
    elif args.command == "update":
        args.collection = workspace.resolve_collection(args.collection)
        params = {"collection": args.collection, "id": args.id}
        for key in ("title", "description", "url", "path"):
            if getattr(args, key) is not None:
                params[key] = getattr(args, key)
        if args.clear_parent and args.parent:
            raise ValidationError("use either --parent or --clear-parent, not both")
        if args.parent:
            params["parent"] = args.parent
        elif args.clear_parent:
            params["parent"] = None
        if args.tag:
            params["tags"] = args.tag
        fields = _typed_fields(workspace.get_collection(args.collection), args.field, args.secret)
        if fields:
            params["fields"] = fields
        if args.force:
            params["force"] = True
        if len(params) == 2 + bool(args.force):
            raise ValidationError(
                "nothing to change: give at least one of --title, --description, --field ..."
            )
        _emit(box.call("update_item", params), args.json, _item_lines)
    elif args.command == "start":
        params = {"collection": args.collection, "id": args.id}
        for key in ("branch", "to_state", "minutes"):
            if getattr(args, key):
                params[key] = getattr(args, key)
        if args.force:
            params["force"] = True
        data = box.call("start_item", params)
        _emit(
            data,
            args.json,
            lambda d: [*_item_lines(d), f"  suggested branch: {d['suggested_branch']}"],
        )
    elif args.command == "note":
        params = {"collection": args.collection, "id": args.id, "text": " ".join(args.text)}
        _emit(box.call("add_note", params), args.json, _item_lines)
    elif args.command == "done":
        params = {"collection": args.collection, "id": args.id}
        if args.note:
            params["note"] = args.note
        if args.no_changelog:
            params["changelog"] = False
        if args.force:
            params["force"] = True
        _emit(box.call("finish_item", params), args.json, _item_lines)
    elif args.command in {"claim", "release"}:
        params = {"collection": args.collection, "id": args.id}
        if args.force:
            params["force"] = True
        if args.command == "claim" and args.minutes:
            params["minutes"] = args.minutes
        _emit(box.call(f"{args.command}_item", params), args.json, _item_lines)
    elif args.command == "verify":
        return _cmd_verify(args, workspace, box)
    elif args.command == "mark-verified":
        data = box.call("mark_verified", {"collection": args.collection, "id": args.id})
        _emit(data, args.json, _item_lines)
    else:  # move
        data = box.call(
            "move_item",
            {
                "collection": args.collection,
                "id": args.id,
                "to_state": args.state,
                **({"through": True} if args.through else {}),
                **({"force": True} if args.force else {}),
            },
        )
        _emit(data, args.json, _item_lines)
    return 0


_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "init": _cmd_init,
    "import": _cmd_import,
    "delete": _cmd_delete,
    "mcp": _cmd_mcp,
    "doctor": _cmd_doctor,
    "ui": _cmd_ui,
    "issues": _cmd_issues,
    "briefing": _cmd_briefing,
    "discover": _cmd_discover,
    "connect": _cmd_connect,
    "send": _cmd_send,
    "report": _cmd_report,
    "preset": _cmd_preset,
    "overflow": _cmd_overflow,
    "retention": _cmd_retention,
    "connectors": _cmd_connectors,
    "secrets": _cmd_secrets,
    "projects": _cmd_projects,
    "setup": _cmd_setup,
    "record": _cmd_record,
    "capture": _cmd_capture,
    "whats-new": _cmd_whats_new,
    "feedback": _cmd_feedback,
    "init-agent": _cmd_init_agent,
    "agent-guide": _cmd_agent_guide,
    "update-agent": _cmd_update_agent,
    "upgrade": _cmd_upgrade,
    "modes": _cmd_modes,
    "actions": _cmd_actions,
    "addons": addons_cli.run,
    "hooks": lambda args: hooks_cli.run(args, lambda: _workspace_folder(args.workspace)),
    "extensions": lambda args: extensions_cli.run(args),
    "hook": lambda args: extensions_cli.run_hook(args),
    "registry": lambda args: registry_cli.run(args),
    "docs": lambda args: docs_cli.run(args, _resolve_workspace(args.workspace)),
    "permissions": lambda args: permissions_cli.run(args, _resolve_workspace(args.workspace)),
    "private": lambda args: private_cli.run_private(
        args, lambda: _resolve_workspace(args.workspace)
    ),
    "improve": lambda args: improve.run(args, lambda: _resolve_workspace(args.workspace)),
    "usage": lambda args: usage.run(
        args, lambda: _resolve_workspace(args.workspace), datetime.date.today().isoformat()
    ),
    "crew": lambda args: crew_cli.run(args, lambda: _resolve_workspace(args.workspace)),
    "eval": lambda args: evals.run(args, lambda: _workspace_folder(args.workspace)),
    "compact": lambda args: compact.run(args, lambda: _resolve_workspace(args.workspace)),
    "ask": lambda args: crew_cli.run(args, lambda: _resolve_workspace(args.workspace)),
    "shot": shot.run,
    "profile": profiles_cli.run,
    "guard": lambda args: guard_cli.run(args, lambda: _workspace_folder(args.workspace)),
    "save": lambda args: private_cli.run_save(args, lambda: _resolve_workspace(args.workspace)),
    "sync": lambda args: private_cli.run_sync(args, lambda: _resolve_workspace(args.workspace)),
    "log": lambda args: log_cli.run(
        args, log_cli.workspace_or_none(lambda: _workspace_folder(args.workspace))
    ),
    "run": _cmd_actions,
    "stop": _cmd_actions,
    "skills": _cmd_actions,
    "batch": _cmd_batch,
}


def _profile_folder(args: argparse.Namespace) -> Path:
    """The folder whose settings a command uses: of the workspace it names, else of where it is run."""
    given = getattr(args, "workspace", None) or os.environ.get("KEEL_WORKSPACE")
    if not given and args.command == "init":
        given = getattr(args, "path", None)
    return Path(given or ".")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        if args.command != "profile":
            used = profiles.apply(_profile_folder(args))
            if used and args.command == "ui":
                print(f"keel: using the {used.name} profile of {used.folder}", file=sys.stderr)
        return _HANDLERS.get(args.command, _cmd_with_toolbox)(args)
    except KeelError as error:
        print(f"keel: {error}", file=sys.stderr)
        return 1
