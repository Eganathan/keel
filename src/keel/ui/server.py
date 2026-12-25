"""The local web UI: a small HTTP server on this machine only, serving one page and a JSON API.

Standard library only, no framework. Who may talk to it: only a browser that was given the session token (the
URL `keel ui` opens), which then holds it in an HTTP-only, same-site cookie; API calls must also carry a custom
header (a cross-site page cannot add one) and a local `Host` name (which stops DNS rebinding). It binds to
127.0.0.1. Everything it does goes through the same `Toolbox`, importers and checks as the command line and the
MCP server, as client `ui`, so the same rules, masking and audit apply.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from keel import (
    __version__,
    addons,
    issues,
    logbook,
    private,
    pulls,
    quicklinks,
    secret_status,
    ship,
)
from keel.agents import plan_agent_files, write_plans
from keel.briefing import project_counts
from keel.connector_checks import (
    last_checks,
    record,
    run_check,
    telegram_chats,
)
from keel.connectors import (
    load_connectors,
    save_connectors,
    secret_ready,
    secret_variable,
    send_cliq,
    send_email,
    send_telegram,
    targets,
)
from keel.discover import discover, overview, track_folder, untrack
from keel.doctor import diagnose
from keel.errors import ConflictError, KeelError, NotFoundError
from keel.gitinfo import is_repository, run_git, warm
from keel.importers import (
    bookmark_warnings,
    bookmarks_items,
    checklist_items,
    docs_items,
    import_warnings,
    run_import,
)
from keel.minimd import to_html
from keel.presets import install_tracker
from keel.projects import PROJECTS, SKIP, belongs_to, project_dir, project_paths
from keel.report import reports_dir
from keel.secrets import SecretRef, keychain_has, keychain_supported, resolve
from keel.setup import setup_status
from keel.store import Workspace
from keel.tools import Audit, Toolbox, ToolError
from keel.ui import (
    actions_api,
    addons_api,
    chat_api,
    collection_api,
    crew_api,
    extensions_api,
    goals_api,
    home_api,
    improve_api,
    issues_api,
    modes_api,
    pulls_api,
    remote,
    running,
    settings_api,
    today_api,
    unattended_api,
)

STATIC = Path(__file__).parent / "static"
HELP = Path(__file__).parent / "help"
MAX_BODY = 1_000_000
MAX_DOC = 500_000
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webmanifest": "application/manifest+json",
}
AGENT_CHOICES = {"skill", "agents-md", "hooks", "mcp", "all"}
REPORT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.pdf$")
OUTBOUND_MODES = {"off", "confirm", "on"}
_LOCK = threading.Lock()  # a workspace has one writer at a time


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class State:
    def __init__(self, folder: Path, create_in: Path, token: str) -> None:
        self.folder = folder  # the workspace folder (it may not exist yet)
        self.create_in = create_in
        self.token = token
        self.key = ""  # set when this server joins the one-per-profile rule
        self.moved = False  # another window asked this one to stop

    @property
    def exists(self) -> bool:
        return (self.folder / Workspace.CONFIG).is_file()

    def workspace(self) -> Workspace:
        if not self.exists:
            raise ApiError(409, "there is no workspace yet: run the setup first")
        return Workspace.open(self.folder)


def _code_of(error: Exception) -> str:
    return str(getattr(error, "code", "error"))


def _status_of(error: Exception) -> int:
    cause: BaseException = error
    if isinstance(error, ToolError) and error.__cause__ is not None:
        cause = error.__cause__  # a ToolError wraps the error that explains the status
    if isinstance(cause, NotFoundError):
        return 404
    if isinstance(cause, ConflictError):
        return 409
    return 400


# -- API handlers: (state, query, body) -> JSON-able ---------------------------------------------------------


def api_state(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "version": __version__,
        "folder": str(state.create_in),
        "workspace": None,
        "in_git": private.toplevel(state.create_in) is not None,
        "collections": [],
        "workflows": [],
    }
    if state.exists:
        ws = state.workspace()
        info["workspace"] = {
            "name": ws.config["name"],
            "root": str(ws.root),
            "project_dir": str(project_dir(ws)),
        }
        context = Toolbox(ws, client="ui").call("get_context")
        info["collections"] = context["collections"]
        info["workflows"] = context["workflows"]
        info["issues"] = issues.count(issues.cached(ws))  # what was last read: no network here
        info["pulls"] = issues.count(pulls.cached(ws))
        info["code"] = bool(addons.providing("code"))  # without one the two pages are not offered
    return info


def api_init(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    if state.exists:
        raise ApiError(409, "a workspace already exists here")
    name = str(body.get("name") or state.create_in.name).strip() or state.create_in.name
    workspace = Workspace.init(state.folder, name)
    if body.get("preset", True):
        install_tracker(workspace, definition_of_done=bool(body.get("dod")))
    result: dict[str, Any] = {"ok": True, "name": name}
    home = body.get("home")
    if home in (private.PROJECT, private.SEPARATE) and private.layout(workspace).applies:
        # The workspace is made either way; a problem with where it lives is reported, never fatal.
        try:
            if home == private.PROJECT:
                result["home"] = [private.keep_in_project(workspace)]
            else:
                remote = str(body.get("remote") or "").strip() or None
                result["home"] = private.apply(workspace, private.plan(workspace), remote=remote)
        except KeelError as error:
            result["home_error"] = str(error)
    return result


def api_call(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    box = Toolbox(state.workspace(), client="ui")
    tool = str(body.get("tool", ""))
    if tool not in {t.name for t in box.tools()}:
        raise ApiError(400, f"{tool or 'that tool'} is not available")
    arguments = body.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise ApiError(400, "arguments must be an object")
    return {"result": box.call(tool, arguments)}


def _mcp_commands(root: Path) -> dict[str, str]:
    path = shlex.quote(str(root))
    runner = "keel" if shutil.which("keel") else 'uvx --prerelease allow --from "keelhq[mcp]" keel'
    return {
        "claude": f"claude mcp add keel -- {runner} mcp --workspace {path}",
        "generic": f"{runner} mcp --workspace {path}",
    }


def api_status(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    if not state.exists:
        return {"workspace": False}
    ws = state.workspace()
    project = project_dir(ws)
    found = discover(ws)
    report = diagnose(ws.root)

    def done(what: str) -> bool:
        return not any(p.changed for p in plan_agent_files(project, what))

    def settled(what: str) -> bool:
        try:
            return done(what)
        except (
            ConflictError
        ):  # a file we cannot read: not done, and the wizard will say why on apply
            return False

    agent = {
        "skill": done("skill"),
        "agents_md": done("agents-md"),
        "hooks": settled("hooks"),
        "mcp": settled("mcp"),
    }
    return {
        "workspace": True,
        "project_dir": str(project),
        "projects": {"registered": sum(1 for c in found if c.registered), "found": len(found)},
        "agent": agent,
        "doctor": {"errors": report.errors, "warnings": report.warnings},
        "mcp": _mcp_commands(ws.root),
    }


def api_discover(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    return {"candidates": [c.to_document() for c in discover(state.workspace())]}


def api_discover_apply(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    ws = state.workspace()
    wanted = {str(p) for p in body.get("paths", [])}
    chosen = [
        c.to_item() for c in discover(ws) if c.path in wanted
    ]  # only folders discover itself found
    report = run_import(ws, PROJECTS, chosen, apply=True)
    return {
        "created": len(report.created),
        "unchanged": len(report.unchanged),
        "problems": report.problems,
    }


def api_projects(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """Every project and found folder, with what is in flight and open in each."""
    ws = state.workspace()
    counts = project_counts(ws)
    found = overview(ws)
    base = project_dir(ws)
    latest = ("log", "-1", "--format=%ct")
    folders = {str(row["id"]): base / str(row["path"]) for row in found if row["path"]}
    folders = {pid: folder for pid, folder in folders.items() if is_repository(folder)}
    warm((folder, latest) for folder in folders.values())
    rows = []
    for row in found:
        known = counts.get(str(row["id"]), {})
        folder = folders.get(str(row["id"]))
        when = run_git(folder, *latest) if folder else None
        rows.append(
            {
                **row,
                "in_flight": known.get("in_flight", 0),
                "open": known.get("open", 0),
                "last_commit": int(when or 0),
            }
        )
    return {
        "root": ws.projects_root,
        "auto": ws.projects_auto,
        "projects": rows,
    }


def api_counts(state: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """Items per collection, optionally only those of one project."""
    ws = state.workspace()
    project = (query.get("project") or [""])[0]
    paths = project_paths(ws)
    if project and project not in paths:
        raise ApiError(404, "no such project")
    counts: dict[str, int] = {}
    for collection in ws.list_collections(skip_invalid=True):
        items = ws.list_items(collection.id, skip_invalid=True)
        counts[collection.id] = sum(
            1 for i in items if not project or belongs_to(i, project, paths)
        )
    return {"project": project or None, "counts": counts}


def api_fs(state: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """The folders inside the project folder, for the folder picker. Names only, never file contents; hidden and
    dependency folders are left out and nothing outside the project folder can be listed."""
    ws = state.workspace()
    base = project_dir(ws).resolve()
    relative = (query.get("path") or [""])[0].strip().strip("/")
    folder = (base / relative).resolve()
    try:
        folder.relative_to(base)
    except ValueError:
        raise ApiError(400, "that folder is outside the project folder") from None
    if not folder.is_dir():
        raise ApiError(404, "no such folder")
    tracked = {i.path.strip("/") for i in ws.list_items(PROJECTS, skip_invalid=True) if i.path}
    folders = []
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in SKIP:
            continue
        try:
            entry.resolve().relative_to(base)
        except ValueError:  # a link that leads out of the project folder: not offered
            continue
        path = (folder / entry.name).relative_to(base).as_posix()
        folders.append(
            {
                "name": entry.name,
                "path": path,
                "repository": (entry / ".git").exists(),
                "tracked": path in tracked,
            }
        )
    here = "" if folder == base else folder.relative_to(base).as_posix()
    parent = None if not here else ("/".join(here.split("/")[:-1]))
    return {"path": here, "parent": parent, "folders": folders, "base": base.name}


def api_projects_track(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    ws = state.workspace()
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise ApiError(400, "paths must be a list of folders")
    audit = Audit(ws.root / "local" / "audit.jsonl")
    tracked = []
    for path in paths[:50]:
        candidate = track_folder(ws, path)
        if candidate is not None:
            tracked.append(candidate.id)
            audit.record("track_project", True, PROJECTS, candidate.id, "ui")
    return {"tracked": tracked}


def api_projects_untrack(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    ws = state.workspace()
    project = str(body.get("id", ""))
    untrack(ws, project)
    Audit(ws.root / "local" / "audit.jsonl").record(
        "untrack_project", True, PROJECTS, project, "ui"
    )
    return {"ok": True}


def api_checklist(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    return setup_status(state.workspace())


def api_setup_mode(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    ws = state.workspace()
    ws.set_agent_setup(str(body.get("mode", "")))
    Audit(ws.root / "local" / "audit.jsonl").record(
        "set_setup_mode", True, None, ws.agent_setup, "ui"
    )
    return {"mode": ws.agent_setup}


def _plans(state: State, what: str) -> tuple[Path, Any]:
    if what not in AGENT_CHOICES:
        raise ApiError(400, "what must be one of: " + ", ".join(sorted(AGENT_CHOICES)))
    project = project_dir(state.workspace())
    return project, plan_agent_files(project, what)


def api_agent_preview(state: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    project, plans = _plans(state, (query.get("what") or [""])[0])
    return {
        "files": [
            {
                "label": p.label,
                "path": p.path.relative_to(project).as_posix(),
                "changed": p.changed,
                "diff": p.diff(),
                "proposed": p.proposed,
            }
            for p in plans
        ]
    }


def api_agent_apply(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    project, plans = _plans(state, str(body.get("what", "")))
    return {"written": [p.relative_to(project).as_posix() for p in write_plans(plans)]}


def _help_names() -> list[str]:
    return sorted(p.stem for p in HELP.glob("*.md"))


def _help_title(text: str, fallback: str) -> str:
    match = re.search(r"^#\s+(.+)$", text, re.M)
    return match.group(1).strip() if match else fallback


def api_help_list(_s: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    order = ["getting-started", "concepts", "agents", "onboarding", "connectors", "safety"]
    names = sorted(_help_names(), key=lambda n: (order.index(n) if n in order else len(order), n))
    return {
        "pages": [
            {"name": n, "title": _help_title((HELP / f"{n}.md").read_text(encoding="utf-8"), n)}
            for n in names
        ]
    }


def api_help_page(name: str) -> dict[str, Any]:
    if name not in _help_names():
        raise ApiError(404, "no such help page")
    text = (HELP / f"{name}.md").read_text(encoding="utf-8")
    return {"name": name, "title": _help_title(text, name), "html": to_html(text)}


def api_delete(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """Delete an item. Only people can: agents have no delete tool. The page asks for confirmation first."""
    workspace = state.workspace()
    collection, item = str(body.get("collection", "")), str(body.get("id", ""))
    audit = Audit(workspace.root / "local" / "audit.jsonl")
    try:
        deleted = workspace.delete_item(collection, item, cascade=bool(body.get("cascade")))
    except KeelError:
        audit.record("delete_item", False, collection, item, "ui")
        raise
    audit.record("delete_item", True, collection, item, "ui")
    return {"deleted": deleted}


def _doc_file(workspace: Workspace, collection: str, item_id: str) -> Path:
    """The Markdown file an item points at, only if it lies inside the workspace's own docs folder."""
    item = workspace.get_item(collection, item_id)
    if item.path is None:
        raise ApiError(404, "this item has no file")
    target = (project_dir(workspace) / item.path).resolve()
    if not target.is_relative_to((workspace.root / "docs").resolve()) or target.suffix != ".md":
        raise ApiError(404, "this item's file is not a Keel doc")
    return target


def api_doc(state: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    workspace = state.workspace()
    target = _doc_file(
        workspace, (query.get("collection") or [""])[0], (query.get("id") or [""])[0]
    )
    if not target.is_file():
        raise ApiError(404, "the file does not exist yet")
    text = target.read_text(encoding="utf-8")
    return {"markdown": text, "html": to_html(text)}


def api_render(_state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """Markdown as the page shows it (an item's description). Nothing is read or written."""
    text = body.get("markdown")
    if not isinstance(text, str) or len(text) > MAX_DOC:
        raise ApiError(400, "markdown must be text of at most 500 KB")
    return {"html": to_html(text)}


def api_doc_save(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    workspace = state.workspace()
    target = _doc_file(workspace, str(body.get("collection", "")), str(body.get("id", "")))
    text = body.get("markdown")
    if not isinstance(text, str) or len(text) > MAX_DOC:
        raise ApiError(400, "markdown must be text of at most 500 KB")
    target.parent.mkdir(parents=True, exist_ok=True)
    number, temporary = tempfile.mkstemp(dir=target.parent, prefix=".tmp-", suffix=".md")
    with os.fdopen(number, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(temporary, 0o644)
    os.replace(temporary, target)
    Audit(workspace.root / "local" / "audit.jsonl").record(
        "save_doc", True, str(body.get("collection")), str(body.get("id")), "ui"
    )
    return {"html": to_html(text)}


def _inside_project(workspace: Workspace, text: Any) -> Path:
    """A path the person typed, resolved against the project folder and kept inside it."""
    base = project_dir(workspace).resolve()
    target = (base / str(text or "")).resolve()
    if not text or not target.is_relative_to(base):
        raise ApiError(400, "choose a file or folder inside the project folder")
    if not target.exists():
        raise ApiError(404, "that path does not exist")
    return target


def api_import(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """Bring a Markdown checklist or a folder of Markdown files into a collection. A dry run unless `apply`."""
    workspace = state.workspace()
    collection = str(body.get("collection", ""))
    workspace.get_collection(collection)
    target = _inside_project(workspace, body.get("path"))
    kind = body.get("kind")
    try:
        if kind == "checklist":
            if not target.is_file():
                raise ApiError(400, "a checklist is a file")
            candidates = checklist_items(
                workspace, target, collection, project=body.get("project") or None
            )
        elif kind == "docs":
            if not target.is_dir():
                raise ApiError(400, "docs are imported from a folder")
            candidates = docs_items(target, collection, root=project_dir(workspace).resolve())
        elif kind == "bookmarks":
            if not target.is_file():
                raise ApiError(400, "bookmarks are imported from an exported HTML file")
            candidates = bookmarks_items(target, collection)
        else:
            raise ApiError(400, "kind must be checklist, docs or bookmarks")
    except (
        ValueError,
        UnicodeDecodeError,
    ) as error:  # a link that leaves the folder, or a binary file
        raise ApiError(400, "that file or folder cannot be imported") from error
    apply = bool(body.get("apply"))
    warnings = import_warnings(
        workspace, collection, candidates, kind=kind, project=body.get("project") or None
    )
    if kind == "bookmarks":
        warnings = [*bookmark_warnings(target), *warnings]
    report = run_import(
        workspace,
        collection,
        candidates,
        apply=apply,
        overwrite=bool(body.get("overwrite")),
        warnings=warnings,
    )
    if apply:
        Audit(workspace.root / "local" / "audit.jsonl").record(
            "import", not report.problems, collection, None, "ui"
        )
    return {
        "applied": report.applied,
        "created": report.created,
        "updated": report.updated,
        "unchanged": report.unchanged,
        "skipped": report.skipped,
        "problems": report.problems,
        "warnings": report.warnings,
    }


# -- connectors and reports ----------------------------------------------------------------------------------


def _audit(workspace: Workspace, tool: str, ok: bool, connector: str | None = None) -> None:
    Audit(workspace.root / "local" / "audit.jsonl").record(tool, ok, connector, None, "ui")


def api_connectors(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """The connectors as the page may show them: names, kinds, the names of targets and of the variable that
    holds the secret. Never a chat id, an address or a value."""
    root = state.workspace().root
    settings = load_connectors(root)
    seen = last_checks(root)
    rows = []
    for name, connector in sorted(settings["connectors"].items()):
        row = {
            "name": name,
            "kind": connector["kind"],
            "targets": targets(connector),
            "secret": connector.get("secret_ref"),
            "secret_env": secret_variable(connector),
            "ready": secret_ready(connector),
            "last_check": seen.get(name),
        }
        if connector["kind"] == "email":  # the server and how it is reached; never an address
            row.update({k: connector.get(k) for k in ("host", "port", "security", "username")})
        rows.append(row)
    return {
        "outbound": settings["outbound"],
        "connectors": rows,
        "platform": sys.platform,
        "keychain": keychain_supported(),
    }


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, f"{key} is required")
    return value.strip()


def _secret_ref(body: dict[str, Any]) -> str | None:
    """`env:NAME` or `keychain:NAME` from the form, or None. Only a name, never a value; one place only."""
    variable, entry = body.get("secret_env"), body.get("secret_keychain")
    if variable and entry:
        raise ApiError(400, "give an environment variable or a keychain entry, not both")
    if entry:
        return str(SecretRef("keychain", _text(body, "secret_keychain")))
    return f"env:{_text(body, 'secret_env')}" if variable else None


def _connector_from(body: dict[str, Any], *, draft: bool = False) -> dict[str, Any]:
    """A connector from a form. A `draft` (a setup being checked, not saved) may leave out what only saving needs."""
    kind = body.get("kind")
    wanted = body.get("targets") or {}
    if not isinstance(wanted, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in wanted.items()
    ):
        raise ApiError(400, "targets must be names with their ids or addresses")
    secret = _secret_ref(body)
    if kind == "telegram":
        telegram: dict[str, Any] = {
            "kind": kind,
            "secret_ref": secret or _text(body, "secret_env"),
            "chats": wanted,
        }
        if body.get(
            "api_base"
        ):  # a self-hosted Bot API server (the schema checks it is http or https)
            telegram["api_base"] = str(body["api_base"])
        return telegram
    if kind == "cliq":
        return {"kind": kind, "secret_ref": secret or _text(body, "secret_env")}
    if kind == "email":
        connector: dict[str, Any] = {
            "kind": kind,
            "host": _text(body, "host"),
            "from": (body.get("sender") or "check@localhost") if draft else _text(body, "sender"),
            "security": body.get("security") or "starttls",
            "recipients": wanted,
        }
        if body.get("port"):
            connector["port"] = body["port"]
        if body.get("username"):
            connector["username"] = body["username"]
        if secret:
            connector["secret_ref"] = secret
        return connector
    raise ApiError(400, "kind must be telegram, cliq or email")


def api_connector_save(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    workspace = state.workspace()
    name = _text(body, "name")
    settings = load_connectors(workspace.root)
    settings["connectors"][name] = _connector_from(body)
    try:
        save_connectors(workspace.root, settings)  # validates the whole file against its schema
    except KeelError:
        _audit(workspace, "connector_save", False, name)
        raise
    _audit(workspace, "connector_save", True, name)
    return {"ok": True}


TEST_TEXT = "Test message from Keel. If you can read this, the connector works."


def _named_connector(state: State, body: Any) -> tuple[Workspace, str | None, dict[str, Any]]:
    """The connector a request is about: a saved one by `name`, or an unsaved `draft` (the same fields as a save
    request) so a setup can be checked before it is stored. A draft has no name and leaves no record."""
    workspace = state.workspace()
    if isinstance(body.get("draft"), dict):
        return workspace, None, _connector_from(body["draft"], draft=True)
    name = _text(body, "name")
    connector = load_connectors(workspace.root)["connectors"].get(name)
    if connector is None:
        raise ApiError(404, "there is no connector with that name")
    return workspace, name, connector


def _connector_secret(connector: dict[str, Any]) -> str | None:
    reference = connector.get("secret_ref")
    return resolve(SecretRef.parse(str(reference))) if reference else None


def api_connector_check(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """Prove a connector works without sending anything: the bot (Telegram), the login (email), the address's
    shape (Cliq). A failure is a normal answer in plain words, not an error status."""
    workspace, name, connector = _named_connector(state, body)
    result = run_check(connector, lambda: _connector_secret(connector))
    if name is not None:
        record(workspace.root, name, ok=result["ok"], note=result["note"])
    _audit(workspace, "connector_check", result["ok"], name)
    return result


def api_connector_discover(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """The Telegram chats that have written to the bot, so one can be picked instead of typed."""
    workspace, name, connector = _named_connector(state, body)
    if connector["kind"] != "telegram":
        raise ApiError(400, "only Telegram connectors can list their chats")
    try:
        chats = telegram_chats(connector, _connector_secret(connector) or "")
    except KeelError as error:
        return {"ok": False, "problem": str(error)}
    _audit(workspace, "connector_discover", True, name)
    return {"ok": True, "chats": chats}


def api_connector_targets(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """Add or remove targets (Telegram chats, email recipients) of a saved connector, so the page never has to
    read or send back an id or an address. `add` maps a new target name to its id or address."""
    workspace = state.workspace()
    name = _text(body, "name")
    settings = load_connectors(workspace.root)
    connector = settings["connectors"].get(name)
    if connector is None:
        raise ApiError(404, "there is no connector with that name")
    key = {"telegram": "chats", "email": "recipients"}.get(connector["kind"])
    if key is None:
        raise ApiError(400, "this kind of connector has no targets")
    added, removed = body.get("add") or {}, body.get("remove") or []
    if not isinstance(added, dict) or not isinstance(removed, list):
        raise ApiError(400, "add is a mapping and remove is a list of target names")
    kept = {k: v for k, v in connector[key].items() if k not in removed}
    connector[key] = {**kept, **{str(k): str(v) for k, v in added.items()}}
    try:
        save_connectors(workspace.root, settings)
    except KeelError:
        _audit(workspace, "connector_targets", False, name)
        raise
    _audit(workspace, "connector_targets", True, name)
    return {"ok": True, "targets": sorted(connector[key])}


def api_pins(state: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """The pinned quick links for the sidebar; with `all=1`, every entry for the manage page."""
    ws = state.workspace()
    installed = quicklinks.has_quick_links(ws)
    body: dict[str, Any] = {"installed": installed, "pinned": quicklinks.pinned(ws)}
    if (query.get("all") or [""])[0] == "1":
        body["entries"] = quicklinks.entries(ws)
    return body


def api_pins_order(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    ws = state.workspace()
    ids = body.get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ApiError(400, "ids must be a list of quick link ids")
    quicklinks.set_pinned(ws, ids)
    _audit(ws, "pin_order", True)
    return {"pinned": [p["id"] for p in quicklinks.pinned(ws)]}


def api_quick_links_add(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    ws = state.workspace()
    quicklinks.install_quick_links(ws)
    _audit(ws, "quick_links_add", True)
    return {"ok": True}


def api_secrets(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """Every secret the workspace refers to and whether this page can find it; never a value."""
    return {
        "secrets": secret_status.secrets(state.workspace()),
        "platform": sys.platform,
        "keychain": keychain_supported(),
    }


def api_secret_status(_s: State, query: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    """Whether a secret is available to this page: `found` or not, never the value. Note it reflects the
    environment this page runs in, which an agent's tools may not share."""
    source = (query.get("source") or [""])[0]
    name = (query.get("name") or [""])[0]
    if source not in {"env", "keychain"} or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name):
        raise ApiError(400, "give source (env or keychain) and a plain name")
    found = bool(os.environ.get(name)) if source == "env" else keychain_has(name)
    return {"source": source, "name": name, "found": found}


def api_connector_test(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    """Send one short test message through a connector. A person's click, so it works whatever the master
    switch says (that switch governs what an agent may send); it is logged by connector and target, never text."""
    workspace, name, connector = _named_connector(state, body)
    if name is None:
        raise ApiError(400, "a test message needs a saved connector")
    kind, to = connector["kind"], str(body.get("to") or "")
    wanted = connector.get("chats") if kind == "telegram" else connector.get("recipients")
    if kind != "cliq" and to not in (wanted or {}):
        raise ApiError(400, "choose one of this connector's targets")
    try:
        secret = _connector_secret(connector)
        if kind == "telegram":
            send_telegram(connector, secret or "", connector["chats"][to], TEST_TEXT)
        elif kind == "email":
            send_email(connector, secret, connector["recipients"][to], "Keel test", TEST_TEXT)
        else:
            send_cliq(secret or "", TEST_TEXT)
        result: dict[str, Any] = {"ok": True, "note": "the test message was sent"}
    except KeelError as error:
        result = {"ok": False, "problem": str(error), "note": str(error)}
    record(workspace.root, name, ok=result["ok"], note=result["note"])
    Audit(workspace.root / "local" / "audit.jsonl").record(
        "connector_test", result["ok"], name, to or None, "ui"
    )
    return result


def api_connector_remove(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    workspace = state.workspace()
    name = _text(body, "name")
    settings = load_connectors(workspace.root)
    if name not in settings["connectors"]:
        raise NotFoundError("there is no connector with that name")
    del settings["connectors"][name]
    save_connectors(workspace.root, settings)
    _audit(workspace, "connector_remove", True, name)
    return {"ok": True}


def api_outbound(state: State, _q: dict[str, list[str]], body: Any) -> dict[str, Any]:
    workspace = state.workspace()
    mode = body.get("mode")
    if mode not in OUTBOUND_MODES:
        raise ApiError(400, "mode must be off, confirm or on")
    settings = load_connectors(workspace.root)
    settings["outbound"] = mode
    save_connectors(workspace.root, settings)
    _audit(workspace, "connector_outbound", True)
    return {"outbound": mode}


def api_reports(state: State, _q: dict[str, list[str]], _b: Any) -> dict[str, Any]:
    folder = reports_dir(state.workspace().root)
    found = (
        sorted(p for p in folder.iterdir() if p.is_file() and REPORT_NAME.match(p.name))
        if folder.is_dir()
        else []
    )
    return {
        "reports": [
            {"name": p.name, "bytes": p.stat().st_size, "modified": int(p.stat().st_mtime)}
            for p in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)
        ]
    }


def report_file(state: State, name: str) -> Path | None:
    """A PDF in the reports folder, by exact name; anything else (a path, a dot-file, another type) is None."""
    if not state.exists or not REPORT_NAME.match(name):
        return None
    path = reports_dir(state.folder) / name
    return path if path.is_file() and not path.is_symlink() else None


GET_ROUTES = {
    "/api/state": api_state,
    "/api/setup/status": api_status,
    "/api/setup/discover": api_discover,
    "/api/setup/agent": api_agent_preview,
    "/api/setup/checklist": api_checklist,
    "/api/projects": api_projects,
    "/api/counts": api_counts,
    "/api/fs": api_fs,
    "/api/help": api_help_list,
    "/api/doc": api_doc,
    "/api/connectors": api_connectors,
    "/api/secrets": api_secrets,
    "/api/pins": api_pins,
    "/api/secrets/status": api_secret_status,
    "/api/reports": api_reports,
}
POST_ROUTES = {
    "/api/call": api_call,
    "/api/item/delete": api_delete,
    "/api/doc/save": api_doc_save,
    "/api/render": api_render,
    "/api/import": api_import,
    "/api/connectors/save": api_connector_save,
    "/api/pins/order": api_pins_order,
    "/api/preset/quick-links": api_quick_links_add,
    "/api/connectors/check": api_connector_check,
    "/api/connectors/discover": api_connector_discover,
    "/api/connectors/targets": api_connector_targets,
    "/api/connectors/test": api_connector_test,
    "/api/connectors/remove": api_connector_remove,
    "/api/connectors/outbound": api_outbound,
    "/api/setup/init": api_init,
    "/api/setup/discover": api_discover_apply,
    "/api/setup/agent": api_agent_apply,
    "/api/setup/mode": api_setup_mode,
    "/api/projects/track": api_projects_track,
    "/api/projects/untrack": api_projects_untrack,
}

GET_ROUTES.update(modes_api.GET)
POST_ROUTES.update(modes_api.POST)
GET_ROUTES.update(actions_api.GET)
POST_ROUTES.update(actions_api.POST)
GET_ROUTES.update(extensions_api.GET)
POST_ROUTES.update(extensions_api.POST)
GET_ROUTES.update(unattended_api.GET)
POST_ROUTES.update(unattended_api.POST)
GET_ROUTES.update(home_api.GET)
POST_ROUTES.update(home_api.POST)
GET_ROUTES.update(crew_api.GET)
GET_ROUTES.update(goals_api.GET)
GET_ROUTES.update(today_api.GET)
POST_ROUTES.update(collection_api.POST)
POST_ROUTES.update(crew_api.POST)
POST_ROUTES.update(goals_api.POST)
GET_ROUTES.update(issues_api.GET)
POST_ROUTES.update(issues_api.POST)
GET_ROUTES.update(pulls_api.GET)
GET_ROUTES.update(addons_api.GET)
GET_ROUTES.update(improve_api.GET)
GET_ROUTES.update(settings_api.GET)
POST_ROUTES.update(improve_api.POST)
UNLOCKED = actions_api.UNLOCKED | issues_api.UNLOCKED | pulls_api.UNLOCKED | addons_api.UNLOCKED
POST_ROUTES.update(addons_api.POST)
POST_ROUTES.update(pulls_api.POST)
GET_ROUTES.update(chat_api.GET)
POST_ROUTES.update(chat_api.POST)


NEEDS_LINK = """<!doctype html><meta charset="utf-8"><title>Keel needs its session link</title>
<style>body{font:15px/1.6 system-ui,sans-serif;max-width:560px;margin:12vh auto;padding:0 20px;color:#e6edf5;background:#0b0f14}
code{background:#172130;padding:1px 6px;border-radius:5px}h1{font-size:22px}a{color:#2dd4bf}</style>
<h1>Keel needs its session link</h1>
<p>This page only opens from the link that <code>keel ui</code> prints in your terminal. The link carries a one-time
token, so a bare address, an old link or a link from another run is refused. That keeps other pages and programs
on this machine out.</p>
<p><strong>To get in:</strong> run <code>keel ui</code> again and open the link it prints (or let it open your
browser).</p>
<p><strong>If <code>keel</code> is not found:</strong> <code>uvx</code> alone does not put it on your PATH. Install it
with <code>uv tool install --prerelease allow "keelhq[mcp]"</code>, or try it once with
<code>uvx --prerelease allow --from "keelhq[mcp]" keel ui</code>.</p>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "keel"
    protocol_version = "HTTP/1.1"

    @property
    def state(self) -> State:
        return self.server.state  # type: ignore[attr-defined, no-any-return]

    def handle(self) -> None:
        try:
            super().handle()
        except ConnectionResetError:  # the browser dropped a connection it had kept open
            self.close_connection = True

    def log_message(self, *_: object) -> None:  # quiet: the terminal belongs to the user
        pass

    # -- plumbing ---------------------------------------------------------------------------------------

    def _send(
        self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None
    ) -> None:
        try:
            self._write(status, body, content_type, extra)
        except (BrokenPipeError, ConnectionResetError):  # the page moved on and hung up
            self.close_connection = True

    def _write(
        self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
        )
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json")

    def _text(self, status: int, message: str) -> None:
        self._send(status, message.encode("utf-8"), "text/plain; charset=utf-8")

    def _needs_link(self) -> None:
        """Say, on a page a person opens, why it was refused and how to get in."""
        self._send(401, NEEDS_LINK.encode("utf-8"), "text/html; charset=utf-8")

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]  # type: ignore[index]
        return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _cookie_name(self) -> str:
        # by port: browsers share cookies across ports, so two Keel pages would sign each other out
        return f"keel{self.server.server_address[1]}"  # type: ignore[index]

    def _cookie_ok(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self._cookie_name() and hmac.compare_digest(value, self.state.token):
                return True
        return False

    def _phone(self) -> bool:
        """The request came by the phone's address. This computer's session does not count there, nor a phone's here."""
        return not self._host_ok() and remote.is_phone(self.headers.get("Host", ""))

    def _guard_phone(self, api: bool) -> bool:
        if not remote.known(self.headers.get("Cookie") or ""):
            if api:
                self._text(401, "This phone is not added to Keel, or was removed.")
            else:
                self._send(401, remote.page("").encode("utf-8"), "text/html; charset=utf-8")
            return False
        path = self.path.split("?")[0]
        if api and self.headers.get("X-Keel") != "1":
            self._text(403, "missing header")
            return False
        if api and (why := remote.refused(self.command, path)):
            self._json(403, {"error": why})
            return False
        return True

    def _refused_phone(self, path: str, body: dict[str, Any]) -> str:
        reads = False
        if path == "/api/call" and self.state.exists:
            tools = {t.name: t.tier for t in Toolbox(self.state.workspace(), client="ui").tools()}
            reads = tools.get(str(body.get("tool"))) == "read"
        return remote.refused("POST", path, body, reads)

    def _pair(self, given: dict[str, list[str]]) -> None:
        """Adding a phone: the link shows a page, its button uses the code up."""
        code = (given.get("c") or [""])[0]
        if self.command == "GET":
            self._send(200, remote.page(code).encode("utf-8"), "text/html; charset=utf-8")
            return
        cookie = remote.add(code, (given.get("name") or [""])[0])
        if cookie is None:
            self._send(401, remote.page("").encode("utf-8"), "text/html; charset=utf-8")
        else:
            self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})

    def _guard(self, api: bool) -> bool:
        """True when the request may proceed; otherwise the refusal has been sent."""
        if self._phone():
            return self._guard_phone(api)
        if not self._host_ok():
            self._text(403, "unexpected host name")
            return False
        if not self._cookie_ok():
            if api:
                self._text(401, "Open Keel with `keel ui`: this needs its session link.")
            else:
                self._needs_link()
            return False
        if api and self.headers.get("X-Keel") != "1":
            self._text(403, "missing header")
            return False
        return True

    # -- routes -----------------------------------------------------------------------------------------

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if url.path == "/pair" and self._phone():
            self._pair(parse_qs(url.query))
            return
        if url.path == "/api/phone":
            if self._guard(api=True):
                port = self.server.server_address[1]  # type: ignore[index]
                self._run(lambda: remote.view(int(port)))
            return
        token = (parse_qs(url.query).get("t") or [""])[0]
        if token:
            if not self._host_ok() or not hmac.compare_digest(token, self.state.token):
                self._needs_link()
                return
            cookie = f"{self._cookie_name()}={self.state.token}; HttpOnly; SameSite=Strict; Path=/"
            self._send(302, b"", "text/plain", {"Location": url.path or "/", "Set-Cookie": cookie})
            return
        if url.path.startswith("/api/help/"):
            if self._guard(api=True):
                self._run(lambda: api_help_page(url.path.removeprefix("/api/help/")))
            return
        if url.path.startswith("/report/"):
            if self._guard(api=False):
                path = report_file(self.state, url.path.removeprefix("/report/"))
                if path is None:
                    self._text(404, "not found")
                else:
                    self._send(
                        200,
                        path.read_bytes(),
                        "application/pdf",
                        {"Content-Disposition": f'inline; filename="{path.name}"'},
                    )
            return
        if url.path == "/api/server":
            if self._guard(api=True):
                self._one_server(url.path)
            return
        if url.path.startswith("/api/"):
            handler = GET_ROUTES.get(url.path)
            if not self._guard(api=True):
                return
            if handler is None:
                self._text(404, "not found")
                return
            self._run(lambda: handler(self.state, parse_qs(url.query), None))
            return
        if not self._guard(api=False):
            return
        name = (
            "index.html"
            if url.path in {"", "/"}
            else url.path.removeprefix("/static/")
            if url.path.startswith("/static/")
            else ""
        )
        target = STATIC / name
        if (
            not name
            or target.suffix not in CONTENT_TYPES
            or target.parent != STATIC
            or not target.is_file()
        ):
            self._text(404, "not found")
            return
        self._send(200, target.read_bytes(), CONTENT_TYPES[target.suffix])

    def _between_servers(self, act: str) -> None:
        """Another `keel ui` of this profile asking whether this one is there, or to stop. No session: the key in the
        note this one left is the pass, and it opens nothing else."""
        self.close_connection = True
        given = (self.headers.get("X-Keel-Key") or "").encode("utf-8")
        if not (self._host_ok() and self.state.key and act in {"ping", "quit"}) or not (
            hmac.compare_digest(given, self.state.key.encode("utf-8"))
        ):
            self._text(403, "no")
            return
        if act == "quit":
            self.state.moved = True
        self._json(200, {"ok": True})
        if act == "quit":
            running.stop(self.server)  # type: ignore[arg-type]

    def _one_server(self, path: str) -> None:
        """The page's side of it: who else is running, and which of the two stays."""
        server: ThreadingHTTPServer = self.server  # type: ignore[assignment]
        if path == "/api/server":
            note = running.other(server)
            shown = note and {name: note.get(name, "") for name in ("port", "folder", "since")}
            self._json(200, {"other": shown})
        elif path == "/api/server/use-here":
            running.use_here(server)
            self._json(200, {"ok": True})
        else:  # keep the other one
            self._json(200, {"ok": True})
            running.stop(server)

    def do_POST(self) -> None:
        url = urlparse(self.path)
        if url.path.startswith("/api/keel-ui/"):
            self._between_servers(url.path.removeprefix("/api/keel-ui/"))
            return
        if url.path == "/pair" and self._phone():
            self.close_connection = True
            length = min(int(self.headers.get("Content-Length") or 0), 2000)
            self._pair(parse_qs(self.rfile.read(length).decode("utf-8", "replace")))
            return
        if not self._guard(api=True):
            self.close_connection = True  # the body was not read, and is not the next request
            return
        if url.path in {"/api/server/use-here", "/api/server/leave"}:
            self.close_connection = True  # there is nothing to read in them
            self._one_server(url.path)
            return
        handler = POST_ROUTES.get(url.path)
        if handler is None and url.path != "/api/phone":
            self.close_connection = True
            self._text(404, "not found")
            return
        if "json" not in (self.headers.get("Content-Type") or ""):
            self.close_connection = True  # the body was not read
            self._text(415, "send JSON")
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._text(413, "too large")
            self.close_connection = True
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._text(400, "that is not valid JSON")
            return
        if not isinstance(body, dict):
            self._text(400, "the body must be a JSON object")
            return
        if self._phone() and (why := self._refused_phone(url.path, body)):
            self._json(403, {"error": why})
            return
        if url.path == "/api/phone":
            self._run(lambda: remote.act(body))
            return
        assert handler is not None
        unlocked = UNLOCKED
        held = contextlib.nullcontext() if url.path in unlocked else _LOCK
        with held:
            self._run(lambda: handler(self.state, {}, body))

    def _run(self, action: Any) -> None:
        try:
            self._json(200, action())
        except ApiError as error:
            self._json(error.status, {"error": str(error)})
        except KeelError as error:
            self._json(_status_of(error), {"error": str(error), "code": _code_of(error)})
        except Exception as error:  # a bug: say so, without details
            with contextlib.suppress(Exception):
                folder = self.server.state.folder  # type: ignore[attr-defined]
                logbook.workspace_log(folder).error(
                    "ui",
                    "request failed unexpectedly",
                    path=self.path.split("?")[0],
                    type=type(error).__name__,
                )
            self._json(500, {"error": f"unexpected error ({type(error).__name__})"})


def build_server(folder: Path, create_in: Path, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """A server bound to this machine only. Returns it and its session token."""
    token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.state = State(folder, create_in, token)  # type: ignore[attr-defined]
    return server, token


def over_ssh(port: int) -> str:
    """How to open this page on the computer the person sits at, or "" when that is this one."""
    at = os.environ.get("SSH_CONNECTION", "").split()  # client, its port, this address, its port
    if len(at) != 4:
        return ""
    user = os.environ.get("USER") or "you"
    door = "" if at[3] == "22" else f"-p {at[3]} "
    return (
        "You are on a server, so the link does not open from here. On your own computer:\n"
        "  1. In a new terminal, and leave it open:\n"
        f"     ssh {door}-L {port}:127.0.0.1:{port} {user}@{at[2]}\n"
        "     (or with the name you always use for this server)\n"
        "  2. Open the link above in your browser.\n"
        "For your phone, see Settings, Phone.\n"
    )


def serve(folder: Path, create_in: Path, *, port: int = 8765, open_browser: bool = True) -> None:
    """Run the UI until interrupted, opening the browser on the session link."""
    server: ThreadingHTTPServer | None = None
    token = ""
    for candidate in range(port, port + 20):
        try:
            server, token = build_server(folder, create_in, candidate)
            break
        except OSError:
            continue
    if server is None:
        raise KeelError(f"no free port from {port} to {port + 19}: use --port")
    url = f"http://127.0.0.1:{server.server_port}/?t={token}"
    remote = over_ssh(server.server_port)
    if already := running.join(server):
        print(
            f"Keel is already running for this profile (port {already['port']}). The page asks whether to use it "
            "here or keep that one."
        )
    print(
        f"Keel is running at {url}\n(Open this exact link: it carries a one-time token.) Press Ctrl-C to stop.\n"
        f"{remote}"
        "This terminal stays busy while it runs: use another one for other commands.",
        flush=True,
    )
    if open_browser and not remote:
        webbrowser.open(url)
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGHUP"):  # end like Ctrl-C does, so previews are stopped too
            if number := getattr(signal, name, None):
                signal.signal(number, signal.default_int_handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ship.stop_all()
        running.leave(server)
        server.server_close()
        if server.state.moved:  # type: ignore[attr-defined]
            print("Keel is now open somewhere else: this one has stopped.")
