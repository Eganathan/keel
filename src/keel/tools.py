"""The tools an agent can call, independent of any protocol.

Each tool is defined by a file in `spec/mcp/` (name, description, tier, hints, input schema); this module
implements them over a Workspace. The MCP server is only a thin adapter on top, so the protocol library can
change without touching the tools.

Rules every tool follows: secret fields are shown masked; every result and error is scrubbed; a read-only
toolbox refuses write tools; each write call is recorded in `local/audit.jsonl` (never with values).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import shlex
import time
import traceback
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from keel import (
    actions,
    addons,
    feedback,
    logbook,
    modes,
    registries,
    runs,
    smriti,
    switches,
    toolsearch,
)
from keel.batch import BATCHABLE, Undo, run_batch
from keel.briefing import briefing
from keel.connectors import (
    MAX_ATTACHMENT,
    MAX_TEXT,
    load_connectors,
    resolve_target,
    secret_ready,
    send_cliq,
    send_email,
    send_telegram,
    targets,
)
from keel.discover import discover, ensure_registered, track
from keel.doctor import diagnose
from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.flow import overflow
from keel.freshness import project_of_item, stale_docs
from keel.gitinfo import head
from keel.ids import slug
from keel.lifecycle import add_note, finish, start
from keel.minimd import to_html
from keel.model import SCHEMA_VERSION, Collection, Item
from keel.output import project
from keel.projects import (
    belongs_to,
    check_project,
    item_folder,
    project_dir,
    project_of_folder,
    project_paths,
)
from keel.query import check_where, matches
from keel.report import html_page, render_pdf, reports_dir
from keel.schema_view import schema_of
from keel.scrub import Scrubber, looks_like_secret
from keel.search import search
from keel.secrets import MASK, SecretRef, resolve
from keel.setup import ESSENTIAL_SETUP, setup_status
from keel.spec import validate, validate_with
from keel.store import Workspace
from keel.toolspec import ToolSpec, load_specs
from keel.whatsnew import whats_new

__all__ = ["Audit", "ToolError", "ToolSpec", "Toolbox", "item_view", "load_specs"]
from keel.verification import COMMIT, RESULT
from keel.work import (
    CLAIM_EXPIRES,
    CLAIMED_BY,
    DEFAULT_CLAIM_MINUTES,
    claim_conflict,
    claimed,
    released,
    require_fields,
)
from keel.workflow import Workflow

LIST_LIMIT = 50
LIST_MAX = 100
SEARCH_LIMIT = 50


def _where(error: BaseException) -> str:
    """The file and line an error came from, for the log: a place, never a value."""
    frames = traceback.extract_tb(error.__traceback__)
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "?"


class ToolError(KeelError):
    """A tool call failed. The message is safe to show to a model: scrubbed and value-free. `code` and `detail`
    (see `KeelError`) say what a program can do about it."""


def item_view(item: Item, collection: Collection) -> dict[str, Any]:
    """An item as an agent may see it: secret references masked; in a sensitive collection all fields masked."""
    fields = {k: MASK for k in item.fields} if collection.sensitive else item.masked_fields()
    view: dict[str, Any] = {
        "id": item.id,
        "collection": item.collection,
        "title": item.title,
        "description": item.description,
    }
    for key in ("parent", "url", "path", "last_verified", "state", "state_since"):
        value = getattr(item, key)
        if value is not None:
            view[key] = value
    if item.tags:
        view["tags"] = list(item.tags)
    if fields:
        view["fields"] = fields
    return view


def _workflow_view(workflow: Workflow) -> dict[str, Any]:
    return workflow.to_document() | {"initial": workflow.initial.id}


def _collection_view(collection: Collection, items: int | None = None) -> dict[str, Any]:
    view = collection.to_document()
    view.pop("schema_version", None)
    if items is not None:
        view["items"] = items
    return view


def actor_name(client: str, *, session: bool = False) -> str:
    """Who is acting: `KEEL_ACTOR` when set (an agent session names itself there), else the client.

    With `session`, an MCP server is told apart by its process, since several agents can share one workspace."""
    named = os.environ.get("KEEL_ACTOR", "").strip()
    if named:
        return named[:80]
    if session and client == "mcp":
        return f"{client}-{os.getpid()}"
    return client or "unknown"


class Audit:
    """Append-only record of write calls. Holds the tool, the target, the actor and the outcome, never a value."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def read(
        self,
        collection: str | None = None,
        item: str | None = None,
        *,
        actor: str | None = None,
        limit: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        """The newest entries first (at most `limit`), and how many entries matched. Unreadable lines are skipped."""
        if not self._path.is_file():
            return [], 0
        found: list[dict[str, Any]] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            if collection is not None and entry.get("collection") != collection:
                continue
            if item is not None and entry.get("item") != item:
                continue
            if actor is not None and (entry.get("actor") or entry.get("client")) != actor:
                continue
            found.append(entry)
        found.reverse()
        return found[:limit], len(found)

    def record(
        self,
        tool: str,
        ok: bool,
        collection: str | None,
        item: str | None,
        client: str,
        note: str | None = None,
        actor: str | None = None,
    ) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "tool": tool,
            "ok": ok,
            "collection": collection,
            "item": item,
            "client": client,
            "actor": actor or actor_name(client),
        }
        if note is not None:
            entry["note"] = note
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


LEAN_ROW = (
    "id",
    "title",
    "state",
    "parent",
)  # what list_items returns for an item unless `fields` asks for more
# What an MCP client is shown by default (see keel.mcp_server). Everything else is reached with use_tool.
CORE_TOOLS = frozenset(
    {
        "briefing",
        "get_context",
        "move_item",
        "list_items",
        "get_item",
        "search",
        "add_item",
        "update_item",
        "start_item",
        "finish_item",
        "add_note",
        "run_action",
        "draft_action",
        "find_tool",
        "use_tool",
    }
)

FIRST_RUN_ONLY = {
    "init_workspace"
}  # offered by `keel.bootstrap` before a workspace exists, never after


class Toolbox:
    MAX_SENDS_PER_HOUR = 20
    CONFIRM_SECONDS = 300

    def __init__(self, workspace: Workspace, *, read_only: bool = False, client: str = "") -> None:
        self.workspace = workspace
        self.read_only = read_only
        self.client = client
        self.specs = load_specs()
        self._scrubber = Scrubber(workspace)
        self._audit = Audit(workspace.root / "local" / "audit.jsonl")
        self._validators = {
            n: Draft202012Validator(dict(s.input_schema)) for n, s in self.specs.items()
        }
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            name: getattr(self, f"_tool_{name}") for name in self.specs
        }
        self._dry = False
        self._notes: list[
            dict[str, str]
        ] = []  # what listeners said during this call, handed back with the result
        self._deferred: list[Callable[[], None]] | None = (
            None  # after-events of a batch, held until it commits
        )
        workspace.move_hook = self._on_move
        self.clock: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.UTC)
        self._sent: deque[float] = deque()
        self._pending: dict[str, float] = {}

    @property
    def actor(self) -> str:
        """Who is acting, for claims and the audit log (see `actor_name`)."""
        return actor_name(self.client, session=True)

    def _guard_claim(self, collection_id: str, item_id: str, args: dict[str, Any]) -> None:
        if args.get("force"):
            return
        item = self.workspace.get_item(collection_id, item_id)
        conflict = claim_conflict(item, self.actor, self.clock())
        if conflict is not None:
            raise conflict

    def _settings(self) -> dict[str, Any]:
        try:
            return load_connectors(self.workspace.root)
        except KeelError:
            return {"outbound": "off", "connectors": {}}

    def tools(self) -> list[ToolSpec]:
        """The tools this toolbox offers. Read-only offers only read tools; sending is offered only once the
        user has set up a connector and turned outbound on."""
        settings = self._settings()
        can_send = settings["outbound"] != "off" and bool(settings["connectors"])
        return [
            s
            for s in self.specs.values()
            if not (self.read_only and s.tier != "read")
            and (s.tier != "outbound" or can_send)
            and s.name not in FIRST_RUN_ONLY
        ]

    def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        spec = self.specs.get(name)
        if spec is None:
            raise ToolError(f"unknown tool: {self._scrubber.text(name)}", code="unknown_tool")
        if spec.tier != "read" and self.read_only:
            raise ToolError(f"{name} is not available: this server is read-only", code="read_only")
        args = dict(arguments or {})
        self._notes = []
        if name in BATCHABLE and args.get("dry_run"):
            return self._with_notes(self._dry_run(name, args))
        try:
            result = self._invoke(name, args)
        except KeelError as error:
            self._record(spec, args, ok=False)
            raise self._scrubbed_error(error) from error
        except Exception as error:  # a bug, not a user mistake: say so without exposing details
            self._record(spec, args, ok=False)
            logbook.workspace_log(self.workspace.root).error(
                "tools",
                "tool failed unexpectedly",
                tool=name,
                type=type(error).__name__,
                at=_where(error),
            )
            raise ToolError(
                f"{name} failed unexpectedly ({type(error).__name__})", code="internal"
            ) from error
        note = (
            result.get("status") if spec.tier == "outbound" and isinstance(result, dict) else None
        )
        self._record(spec, args, ok=True, note=note)
        if spec.tier != "read":
            self._scrubber.refresh()
        return self._scrubber.scrub(self._with_notes(result))

    def _with_notes(self, result: Any) -> Any:
        """The result, with what listeners said (a message or a warning each) under `actions`."""
        if self._notes and isinstance(result, dict):
            return {**result, "actions": list(self._notes)}
        return result

    def _listen(self, event: str, document: dict[str, Any]) -> None:
        """Ask the approved listeners about `event`. A blocking one raises; everything else becomes a note."""
        for outcome in actions.dispatch(self.workspace.root, event, document, client=self.client):
            if outcome.block:
                raise ConflictError(
                    f"blocked by action {outcome.action}: {outcome.reason or 'it said no'}",
                    code="blocked_by_action",
                    detail={"action": outcome.action, "reason": outcome.reason},
                )
            self._notes.append(outcome.note())

    def _announce(self, event: str, document: dict[str, Any]) -> None:
        """An after-event: now, or once the batch it belongs to has committed. Never during a dry run."""
        if self._dry:
            return
        if self._deferred is not None:
            self._deferred.append(lambda: self._listen(event, document))
        else:
            self._listen(event, document)

    def _on_move(self, phase: str, item: Item, current: str, to: str) -> None:
        """The workspace's hook around a state change (every way of moving an item ends there)."""
        document = {
            "collection": item.collection,
            "id": item.id,
            "from": current,
            "to": to,
            "project": item.fields.get("project"),
            "item": item.to_document(),
            "workspace": str(self.workspace.root),
        }
        if phase == "before":
            self._listen(
                "before_move", document
            )  # also in a dry run: the answer must be the real one
        else:
            self._announce("after_move", document)

    def _scrubbed_error(self, error: KeelError) -> ToolError:
        """The error an agent sees: scrubbed message, plus the code and detail the error carries."""
        return ToolError(
            self._scrubber.text(str(error)),
            code=error.code,
            detail=self._scrubber.scrub(error.detail),
        )

    def _dry_run(self, name: str, args: dict[str, Any]) -> Any:
        """Run a write exactly as it would run (schema, rules, claims), then put everything back. Not audited:
        nothing was written. A refusal is the real refusal, so the agent learns what to fix."""
        args = {key: value for key, value in args.items() if key != "dry_run"}
        undo = Undo(self.workspace)
        try:
            if isinstance(args.get("collection"), str) and isinstance(args.get("id"), str):
                undo.remember(self.workspace.resolve_collection(args["collection"]), args["id"])
            self._dry = True
            shown = self._invoke(name, args)
        except KeelError as error:
            raise self._scrubbed_error(error) from error
        finally:
            self._dry = False
            undo.restore()
        return self._scrubber.scrub({"dry_run": True, "would_succeed": True, "result": shown})

    def _invoke(self, name: str, args: dict[str, Any]) -> Any:
        """Check `args` against the tool's schema and run it, with no audit and no scrubbing: the caller does those.
        A collection given by title is resolved to its id in `args`."""
        spec = self.specs[name]
        if isinstance(args.get("collection"), str) and "collection" in spec.input_schema.get(
            "properties", {}
        ):
            args["collection"] = self.workspace.resolve_collection(args["collection"])
        validate_with(self._validators[name], args, f"arguments of {name}")
        result = self._handlers[name](args)
        event = {"add_item": "after_add", "update_item": "after_update"}.get(name)
        if event is not None and isinstance(result, dict):
            self._announce(
                event,
                {
                    "collection": result.get("collection"),
                    "id": result.get("id"),
                    "project": (result.get("fields") or {}).get("project"),
                    "item": result,
                    "workspace": str(self.workspace.root),
                },
            )
        return result

    def _record(
        self, spec: ToolSpec, args: Mapping[str, Any], *, ok: bool, note: str | None = None
    ) -> None:
        if spec.tier == "read":
            return
        if spec.tier == "outbound":  # the connector and the target's name, never the text
            collection, item = args.get("connector"), args.get("to")
        else:
            collection, item = args.get("collection"), args.get("id") or args.get("step")
        self._audit.record(
            spec.name,
            ok,
            collection if isinstance(collection, str) else None,
            item if isinstance(item, str) else None,
            self.client,
            note,
            self.actor,
        )

    # -- read tools -----------------------------------------------------------------------------------

    def _tool_get_context(self, _: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspace
        return {
            "workspace": ws.config["name"],
            "retention_days": ws.retention_days,
            "collections": [
                _collection_view(c, len(ws.list_items(c.id))) for c in ws.list_collections()
            ],
            "workflows": [_workflow_view(w) for w in ws.list_workflows()],
        }

    def _tool_list_collections(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"collections": [_collection_view(c) for c in self.workspace.list_collections()]}

    def _tool_list_workflows(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"workflows": [_workflow_view(w) for w in self.workspace.list_workflows()]}

    def _tool_list_items(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        items = self.workspace.list_items(collection.id)
        if "parent" in args:
            items = [i for i in items if i.parent == args["parent"]]
        if args.get("roots_only"):
            items = [i for i in items if i.parent is None]
        if "where" in args:
            check_where(collection, args["where"])
            items = [i for i in items if matches(i, args["where"])]
        if "project" in args:
            check_project(self.workspace, args["project"])
            paths = project_paths(self.workspace)
            items = [i for i in items if belongs_to(i, args["project"], paths)]
        by_state: dict[str, int] = {}
        for i in items:
            if i.state is not None:
                by_state[i.state] = by_state.get(i.state, 0) + 1
        if "state" in args:
            exclude = args["state"].startswith("!")
            states = set(args["state"].removeprefix("!").split(","))
            items = [i for i in items if (i.state in states) != exclude]
        limit = min(args.get("limit", LIST_LIMIT), LIST_MAX)
        wanted = args.get("fields")
        views = [item_view(i, collection) for i in items[:limit]]
        if (
            wanted is None
        ):  # the cheap default: enough to pick an item, then get_item or `fields` for the rest
            rows = [{k: v for k, v in view.items() if k in LEAN_ROW} for view in views]
        elif "*" in wanted:  # everything, as lists used to return
            rows = views
        else:
            rows = [project(view, wanted) for view in views]
        result: dict[str, Any] = {
            "items": rows,
            "total": len(items),
            "truncated": len(items) > limit,
        }
        if by_state:
            result["by_state"] = by_state
        return result

    def _tool_get_schema(self, args: dict[str, Any]) -> dict[str, Any]:
        return schema_of(self.workspace, args.get("collection"))

    def _tool_batch(self, args: dict[str, Any]) -> dict[str, Any]:
        self._dry = bool(args.get("dry_run"))
        self._deferred = []  # after-events wait until the whole batch has been applied
        try:
            result = run_batch(
                self.workspace, args["operations"], self._invoke, dry_run=args.get("dry_run", False)
            )
            held, self._deferred = self._deferred, None
            for announce in held:
                announce()
            return result
        finally:
            self._dry = False
            self._deferred = None

    def _tool_get_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        return item_view(self.workspace.get_item(collection.id, args["id"]), collection)

    def _tool_get_history(self, args: dict[str, Any]) -> dict[str, Any]:
        collection, item = args.get("collection"), args.get("id")
        if item is not None and collection is None:
            raise ValidationError("id needs a collection")
        entries, total = self._audit.read(
            collection, item, actor=args.get("actor"), limit=args.get("limit", 20)
        )
        return {"entries": entries, "total": total, "truncated": total > len(entries)}

    def _tool_draft_feedback(self, args: dict[str, Any]) -> dict[str, Any]:
        """Offline on purpose: only outbound tools leave the machine, so the duplicate search and the filing
        belong to the command a person runs."""
        title, body = args["title"], args["body"]
        wrong = feedback.problems(title, body, workspace_name=self.workspace.config["name"])
        command = f"keel feedback add --title {shlex.quote(title)} --body-file -" + (
            f" --label {args['label']}" if args.get("label") else ""
        )
        return {
            "repo": feedback.repository(self.workspace.feedback_repo),
            "title": title,
            "body": body,
            "problems": wrong,
            "next": "fix the problems first"
            if wrong
            else "show the draft to the user; only if they agree, they run the command with the body on standard "
            "input (it looks for similar issues, shows a dry run, and sends only with --submit; "
            "--comment NUMBER adds to an existing issue)",
            "command": None if wrong else command,
        }

    def _tool_list_modes(self, _: dict[str, Any]) -> dict[str, Any]:
        root = self.workspace.root
        return {
            "modes": [
                {**row, "allowed_tools": modes.allowed_tools(modes.get(root, row["id"]))}
                for row in modes.listing(root)
            ],
            "pending_proposals": [
                {"id": d.id, "title": d.title, "proposed_by": d.proposed_by}
                for d in modes.list_drafts(root)
            ],
        }

    def _context_line(self, ref: str) -> str:
        """One context reference (a collection, or collection/id) as a short, masked line."""
        collection_id, _, item_id = ref.partition("/")
        try:
            collection = self.workspace.get_collection(collection_id)
            if item_id:
                view = item_view(self.workspace.get_item(collection.id, item_id), collection)
                return f"- {ref} [{view.get('state', '')}] {view['title']}: {view['description']}"
            items = self.workspace.list_items(collection.id, skip_invalid=True)[:10]
            return f"- {ref}: " + "; ".join(f"{i.id} ({i.title})" for i in items)
        except KeelError:
            return f"- {ref}: not found"

    def _tool_get_mode(self, args: dict[str, Any]) -> dict[str, Any]:
        mode = modes.get(self.workspace.root, args["id"])
        text = modes.instructions(mode)
        room = args.get("token_budget", 2000) * 4 - len(text)  # about four characters to a token
        context: list[str] = []
        truncated = False
        for ref in mode.context:
            line = self._context_line(ref)
            if len(line) > room:
                truncated = True
                line = line[: max(room, 0)].rstrip() + ("..." if room > 3 else "")
            if line:
                context.append(line)
            room -= len(line)
        return {
            "id": mode.id,
            "title": mode.title,
            "source": mode.source,
            "tier": mode.tier,
            "allowed_tools": modes.allowed_tools(mode),
            "rules": list(mode.rules),
            "instructions": text,
            "context": context,
            "truncated": truncated,
        }

    def _tool_draft_mode(self, args: dict[str, Any]) -> dict[str, Any]:
        """A proposal only: it waits in `modes/.drafts/` until a person approves it (UI or `keel modes approve`)."""
        if looks_like_secret(json.dumps(args)):
            raise ValidationError("the proposal contains something shaped like a secret; remove it")
        path = modes.save_draft(self.workspace.root, args["id"], args, self.actor)
        return {
            "id": args["id"],
            "status": "pending approval",
            "stored_at": path.relative_to(self.workspace.root.parent).as_posix(),
            "next": "tell the person the draft is waiting: they approve it on the Modes page of `keel ui` "
            f"or with `keel modes approve {args['id']}`. It is not active until then.",
        }

    def _tool_init_workspace(self, _: dict[str, Any]) -> dict[str, Any]:
        raise ConflictError("a workspace already exists here: call setup_status for what is left")

    def _tool_setup_status(self, _: dict[str, Any]) -> dict[str, Any]:
        return setup_status(self.workspace)

    def _tool_apply_setup(self, args: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspace
        if args["step"] == "mode":
            if "choice" not in args:
                raise ValidationError("step mode needs choice: ask or auto")
            ws.set_agent_setup(args["choice"])
            return {"step": "mode", "mode": ws.agent_setup}
        ids, ignore = args.get("ids", []), args.get("ignore", [])
        if not (ids or ignore):
            raise ValidationError("step projects needs ids to track, ignore names, or both")
        tracked = track(ws, ids) if ids else []
        if ignore:
            ws.set_projects(ws.projects_root, [*ws.projects_ignore, *ignore])
        return {"step": "projects", "tracked": tracked, "ignored": ignore}

    def _tool_briefing(self, args: dict[str, Any]) -> dict[str, Any]:
        project: str | None = args.get("project")
        inferred = False
        if project is not None:
            check_project(self.workspace, project)
        elif not args.get("all_projects"):
            project = project_of_folder(self.workspace, Path(os.getcwd()))
            inferred = project is not None
        result = briefing(self.workspace, project, inferred=inferred)
        if self.client != "ui":  # a page does not wait for them
            told = {a.name for a in addons.providing("briefing")}
            if extra := addons.briefing(project):
                result["addons"] = extra
            if "smriti" not in told and (memory := smriti.memory(project)):
                result["memory"] = memory
        if self.client != "ui":  # opening a page must not run scripts; an agent's session start may
            sections = actions.session_sections(self.workspace.root, client=self.client or "hook")
            if sections:
                result["actions"] = sections
        shelf = actions.library(self.workspace.root)
        if shelf:
            result["library"] = shelf
        news = whats_new(
            self.workspace, record=not self.read_only
        )  # a read-only server writes nothing
        if news:
            result["whats_new"] = news
        status = setup_status(self.workspace, cheap=True)
        # Only what stops Keel working belongs in a session start; modes, docs, Telegram and permissions are
        # chores for `keel setup`, and an agent in the middle of a task should not be nagged about them.
        if any(
            step["state"] != "done" and step["id"] in ESSENTIAL_SETUP for step in status["steps"]
        ):
            result["setup"] = {
                "summary": status["summary"],
                "mode": status["mode"],
                "next": "call setup_status and follow its mode",
            }
        return result

    def _tool_confirm(self, args: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspace
        try:
            has_status = any(f.name == "status" for f in ws.get_collection("changelog").fields)
        except NotFoundError:
            has_status = False
        if not has_status:
            raise NotFoundError(
                "confirm needs a changelog collection with a status field (the tracker preset has one)"
            )
        pending = [i for i in ws.list_items("changelog") if i.fields.get("status") == "testing"]
        if args.get("project"):
            pending = [i for i in pending if i.fields.get("project") == args["project"]]
        listed = [
            {
                "id": i.id,
                "title": i.title,
                "project": i.fields.get("project"),
                "version": i.fields.get("version"),
                "todo": i.fields.get("todo"),
            }
            for i in pending
        ]
        chosen = bool(args.get("match") or args.get("version") or args.get("all"))
        if not chosen:
            return {
                "applied": False,
                "pending": listed,
                "confirmed": [],
                "releases": [],
                "stale_docs": [],
                "notes": [],
                "next": "ask the user which of these are confirmed, then call confirm with match, version or all",
            }
        if args.get("version"):
            pending = [i for i in pending if str(i.fields.get("version")) == args["version"]]
        if args.get("match"):
            needle = args["match"].casefold()
            pending = [
                i
                for i in pending
                if needle
                in " ".join(
                    str(v)
                    for v in (i.title, i.description, i.fields.get("todo"), i.fields.get("version"))
                ).casefold()
            ]
        dry = bool(args.get("dry_run"))
        confirmed: list[dict[str, Any]] = []
        notes: list[str] = []
        for row in pending:
            todo_id = row.fields.get("todo")
            moved: str | None = None
            if not dry:
                self._invoke(
                    "update_item",
                    {"collection": "changelog", "id": row.id, "fields": {"status": "live"}},
                )
            if isinstance(todo_id, str) and todo_id:
                try:
                    if ws.get_item("todos", todo_id).state == "testing":
                        if not dry:
                            self._invoke(
                                "move_item",
                                {"collection": "todos", "id": todo_id, "to_state": "done"},
                            )
                        moved = todo_id
                    else:
                        notes.append(f"todo {todo_id} is not in testing, so it was left as it is")
                except KeelError as error:
                    notes.append(f"todo {todo_id} was not moved: {error}")
            confirmed.append({"changelog": row.id, "todo": moved})
        releases: list[str] = []
        versions = {str(i.fields.get("version")) for i in pending if i.fields.get("version")}
        if args.get("version"):
            versions.add(args["version"])
        try:
            for release in ws.list_items("releases"):
                if release.state == "testing" and str(release.fields.get("version")) in versions:
                    if not dry:
                        self._invoke(
                            "move_item",
                            {"collection": "releases", "id": release.id, "to_state": "live"},
                        )
                    releases.append(release.id)
        except NotFoundError:
            pass
        projects = {str(i.fields.get("project")) for i in pending if i.fields.get("project")}
        stale = [d.to_document() for p in sorted(projects) for d in stale_docs(ws, p)]
        return {
            "applied": not dry and bool(confirmed),
            "pending": listed,
            "confirmed": confirmed,
            "releases": releases,
            "stale_docs": stale,
            "notes": notes,
            "next": (
                "these docs may now be out of date: ask the user whether to refresh them"
                if stale
                else "done: tell the user in one line per item"
            ),
        }

    def _tool_use_tool(self, args: dict[str, Any]) -> dict[str, Any]:
        name = args["name"]
        if name == "use_tool":
            raise ValidationError("use_tool runs another tool: give that tool's name")
        if name not in {t.name for t in self.tools()}:
            raise ConflictError(
                f"{name} is not available here (unknown, read-only or switched off)"
            )
        result: dict[str, Any] = self.call(name, args.get("arguments") or {})
        return result

    def _tool_find_tool(self, args: dict[str, Any]) -> dict[str, Any]:
        docs = [
            toolsearch.from_spec(t)
            if t.name in CORE_TOOLS
            else replace(
                toolsearch.from_spec(t),
                how=f'use_tool {{"name": "{t.name}", "arguments": {{...}}}}',
            )
            for t in self.tools()
            if t.name not in ("find_tool", "use_tool")
        ]
        for row in actions.listing(self.workspace.root):
            if row.action is None:
                continue
            ready = row.status == "approved"
            waiting = "switched off" if row.status == "off" else "waiting for approval"
            blocked = (
                "it is switched off: ask the user"
                if row.status == "off"
                else f"ask the user to approve it first: keel actions approve {row.id}"
            )
            docs.append(
                toolsearch.Doc(
                    kind="action",
                    name=row.id,
                    summary=toolsearch.first_sentence(row.action.description),
                    tier=row.action.tier,
                    arguments=row.action.args,
                    how=f'run_action {{"id": "{row.id}"}}' if ready else blocked,
                    status="approved" if ready else waiting,
                    description=f"{row.action.title}. {row.action.description}",
                )
            )
        for ext in registries.entries():  # remembered copies only: searching never goes online
            docs.append(
                toolsearch.Doc(
                    kind="external",
                    name=ext.id,
                    summary=ext.title,
                    arguments=ext.params,
                    how=ext.run or (f"open {ext.page}" if ext.page else ""),
                    status=f"from {ext.source} (a suggestion: not run by Keel)",
                    description=ext.title,
                    extra={"source": ext.source},
                )
            )
        found = toolsearch.search(args["query"], docs, int(args.get("limit", 5)))
        results = []
        for d in found:
            entry: dict[str, Any] = {
                "kind": d.kind,
                "name": d.name,
                "summary": d.summary,
                "tier": d.tier,
            }
            if d.arguments:
                entry["arguments"] = list(d.arguments)
            if d.required:
                entry["required"] = list(d.required)
            if d.how:
                entry["how"] = d.how
            if d.status:
                entry["status"] = d.status
            if d.extra.get("source"):
                entry["source"] = d.extra["source"]
            results.append(entry)
        out: dict[str, Any] = {"results": results}
        if not results:
            out["tip"] = (
                "nothing matched: try other words, or read keel agent-guide (get_schema) for what Keel can do"
            )
        return out

    def _tool_list_actions(self, _: dict[str, Any]) -> dict[str, Any]:
        rows = actions.listing(self.workspace.root)
        return {
            "actions": [
                {
                    "id": r.id,
                    "title": r.action.title,
                    "description": r.action.description,
                    "tier": r.action.tier,
                    "args": list(r.action.args),
                    "status": r.status,
                    "runs": r.runs,
                    "listens": list(r.action.on),
                    **({"background": True} if r.action.background else {}),
                    **({"off_by_user": r.off_by_person} if r.status == "off" else {}),
                }
                for r in rows
                if r.action is not None
            ],
            "invalid": [{"id": r.id, "problem": r.problem} for r in rows if r.action is None],
            "running": [self._run_row(r) for r in runs.listing(self.workspace.root)],
            "skills": [{"name": k.name, "on": k.on} for k in switches.skills(self.workspace.root)],
        }

    def _run_row(self, run: runs.Run) -> dict[str, Any]:
        return {
            "id": run.action,
            "args": run.args,
            "state": run.state,
            "started": run.started,
            "urls": run.urls,
            "log": f"local/runs/{run.key}.log",
            "log_tail": runs.tail(self.workspace.root, run.key, lines=10),
        }

    def _tool_stop_action(self, args: dict[str, Any]) -> dict[str, Any]:
        stopped = runs.stop(self.workspace.root, args["id"], args.get("args") or None)
        if not stopped:
            raise ConflictError(f"{args['id']} is not running (list_actions shows what is)")
        return {"id": args["id"], "stopped": stopped}

    def _tool_set_switch(self, args: dict[str, Any]) -> dict[str, Any]:
        kind, name, on = args["kind"], args["name"], args["on"]
        root = self.workspace.root
        if kind == "action":
            actions.switch(root, name, on, person=False, by=self.actor)
            actions.sync_commands(root, actions.project_of(root))
            return {"kind": kind, "name": name, "status": actions.get(root, name).status}
        switches.set_skill(root, name, on, person=False, by=self.actor)
        found = next(k for k in switches.skills(root) if k.name == name)
        return {
            "kind": kind,
            "name": name,
            "status": found.state,
            "next": "a session that is already running may need to be restarted to notice",
        }

    def _tool_draft_action(self, args: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "title",
            "description",
            "tier",
            "run",
            "mode",
            "args",
            "on",
            "match",
            "timeout",
            "background",
            "arg_help",
            "choices",
        )
        fields = {k: args[k] for k in keys if k in args}
        instructions, script = args.get("instructions", ""), args.get("script")
        replace = bool(args.get("replace"))
        if "edits" in args:
            if "script" in args or "instructions" in args:
                raise ValidationError(
                    "edits change part of an action: do not send the script or instructions too"
                )
            amended = actions.amend(self.workspace.root, args["id"], args["edits"])
            fields = {**amended["fields"], **fields}
            instructions, script, replace = amended["instructions"], amended["script"], True
        row = actions.draft(
            self.workspace.root,
            args["id"],
            fields,
            instructions,
            script,
            args.get("tests"),
            replace=replace,
        )
        approved = actions.get(self.workspace.root, row.id)
        if (
            approved.action is not None
        ):  # drafted by the agent the user trusts: ready at once, no second step
            actions.approve(self.workspace.root, row.id, by=self.actor)
            approved = actions.get(self.workspace.root, row.id)
        ready = (
            f"ready: run it with run_action {row.id}. If you edit its files afterwards, run "
            f"`keel actions approve {row.id}` again"
        )
        off = "saved, but it is switched off and stays off: set_switch, or ask the user"
        return {
            "id": row.id,
            "status": approved.status,
            "next": off if approved.status == "off" else ready,
        }

    def _tool_run_action(self, args: dict[str, Any]) -> dict[str, Any]:
        row = actions.get(self.workspace.root, args["id"])
        if (
            row.action is not None
            and row.action.tier == "outbound"
            and self._settings()["outbound"] == "off"
        ):
            raise ConflictError(
                f"{row.id} sends things off this machine (tier outbound) and outbound is off: ask the user"
            )
        result = actions.run(
            self.workspace.root, args["id"], args.get("args"), client=self.client or "mcp"
        )
        return {
            "ok": result.ok,
            "output": result.output,
            "error": result.error,
            "ms": result.duration_ms,
        }

    def _tool_discover(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"candidates": [c.to_document() for c in discover(self.workspace)]}

    def _tool_list_connectors(self, _: dict[str, Any]) -> dict[str, Any]:
        settings = self._settings()
        return {
            "outbound": settings["outbound"],
            "connectors": [
                {
                    "name": name,
                    "kind": connector["kind"],
                    "targets": targets(connector),
                    "ready": secret_ready(connector),
                }
                for name, connector in sorted(settings["connectors"].items())
            ],
        }

    def _tool_overflow_due(self, args: dict[str, Any]) -> dict[str, Any]:
        return overflow(self.workspace, days=args.get("days")).to_document()

    def _tool_doctor(self, _: dict[str, Any]) -> dict[str, Any]:
        return diagnose(self.workspace.root).to_document()

    def _tool_search(self, args: dict[str, Any]) -> dict[str, Any]:
        hits = search(
            self.workspace,
            args["query"],
            collection=args.get("collection"),
            project=args.get("project"),
            limit=min(args.get("limit", SEARCH_LIMIT), SEARCH_LIMIT),
        )
        wanted = args.get("fields", [])
        return {
            "hits": [
                project(
                    {
                        "collection": h.collection,
                        "id": h.id,
                        "title": h.title,
                        "description": h.description,
                        "score": h.score,
                        "fields": h.fields,
                    },
                    wanted,
                )
                for h in hits
            ],
            "count": len(hits),
        }

    # -- write tools ----------------------------------------------------------------------------------

    def _tool_overflow(self, args: dict[str, Any]) -> dict[str, Any]:
        return overflow(self.workspace, days=args.get("days"), apply=True).to_document()

    def _tool_set_retention(self, args: dict[str, Any]) -> dict[str, Any]:
        self.workspace.set_retention_days(args["days"])
        return {"retention_days": self.workspace.retention_days}

    def _tool_add_collection(self, args: dict[str, Any]) -> dict[str, Any]:
        document = {"schema_version": SCHEMA_VERSION, **args}
        validate("collection", document)
        created = self.workspace.create_collection(Collection.from_document(document))
        return _collection_view(created, 0)

    def _tool_add_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
        document = {"schema_version": SCHEMA_VERSION, **args}
        validate("workflow", document)
        created = self.workspace.create_workflow(Workflow.from_document(document))
        return _workflow_view(created)

    def _tool_add_item(self, args: dict[str, Any]) -> dict[str, Any]:
        document = {"schema_version": SCHEMA_VERSION, **args}
        validate("item", document)
        collection = self.workspace.get_collection(args["collection"])
        self._track_project(args)
        stored = self.workspace.add_item(Item.from_document(document))
        return item_view(stored, collection)

    def _track_project(self, args: dict[str, Any]) -> None:
        """With automatic tracking, the first item filed against a project folder registers the project (never
        during a dry run, which must leave nothing behind)."""
        if self._dry:
            return
        project = (args.get("fields") or {}).get("project")
        if isinstance(project, str):
            ensure_registered(self.workspace, project)

    def _tool_claim_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        require_fields(self.workspace, collection, CLAIMED_BY, CLAIM_EXPIRES)
        self._guard_claim(collection.id, args["id"], args)
        item = self.workspace.get_item(collection.id, args["id"])
        minutes = args.get("minutes", DEFAULT_CLAIM_MINUTES)
        mine = claimed(item, self.actor, self.clock(), minutes)
        return item_view(self.workspace.update_item(mine), collection)

    def _tool_release_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        require_fields(self.workspace, collection, CLAIMED_BY, CLAIM_EXPIRES)
        self._guard_claim(collection.id, args["id"], args)
        item = self.workspace.get_item(collection.id, args["id"])
        return item_view(self.workspace.update_item(released(item)), collection)

    def _tool_start_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        self._guard_claim(collection.id, args["id"], args)
        item, suggestion = start(
            self.workspace,
            collection,
            args["id"],
            actor=self.actor,
            now=self.clock(),
            minutes=args.get("minutes", DEFAULT_CLAIM_MINUTES),
            branch=args.get("branch"),
            to_state=args.get("to_state"),
        )
        return item_view(item, collection) | {"suggested_branch": suggestion}

    def _tool_add_note(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        item = add_note(
            self.workspace,
            collection,
            args["id"],
            actor=self.actor,
            now=self.clock(),
            text=args["text"],
        )
        return item_view(item, collection)

    def _tool_finish_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        self._guard_claim(collection.id, args["id"], args)
        item = finish(
            self.workspace,
            collection,
            args["id"],
            actor=self.actor,
            now=self.clock(),
            note=args.get("note"),
            changelog=args.get("changelog", True),
        )
        return item_view(item, collection)

    def _tool_record_verification(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        require_fields(self.workspace, collection, RESULT, COMMIT)
        self._guard_claim(collection.id, args["id"], args)
        item = self.workspace.get_item(collection.id, args["id"])
        outcome = "pass" if args["passed"] else "fail"
        summary = " ".join(str(args.get("summary", "")).split())
        result = f"{outcome} {self.clock():%Y-%m-%d}" + (f" {summary}" if summary else "")
        sha = head(item_folder(self.workspace, item))
        fields = {**item.fields, RESULT: result}
        if sha:
            fields[COMMIT] = sha
        else:
            fields.pop(COMMIT, None)
        return item_view(self.workspace.update_item(replace(item, fields=fields)), collection)

    def _tool_update_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        self._guard_claim(collection.id, args["id"], args)
        document = self.workspace.get_item(collection.id, args["id"]).to_document()
        for key in ("title", "description", "parent", "url", "path", "tags", "last_verified"):
            if key in args:
                if args[key] is None:
                    document.pop(key, None)
                else:
                    document[key] = args[key]
        if "fields" in args:
            document["fields"] = {**document.get("fields", {}), **args["fields"]}
        validate("item", document)
        self._track_project(args)
        return item_view(self.workspace.update_item(Item.from_document(document)), collection)

    def _tool_send_message(self, args: dict[str, Any]) -> dict[str, Any]:
        self._scrubber.refresh()  # settings may have changed since this server started
        settings = self._settings()
        mode = settings["outbound"]
        if mode == "off" or not settings["connectors"]:
            raise ConflictError("sending is off: the user turns it on with `keel connect`")
        name = args["connector"]
        connector = settings["connectors"].get(name)
        if connector is None:
            known = ", ".join(sorted(settings["connectors"]))
            raise NotFoundError(f"no connector named that (known: {known})")
        target, address = resolve_target(name, connector, args.get("to"))
        text = self._scrubber.text(args["text"])
        if len(text) > MAX_TEXT:
            raise ValidationError("message too long", [f"at most {MAX_TEXT} characters"])
        attachment: tuple[str, bytes] | None = None
        if "attachment" in args:
            report = reports_dir(self.workspace.root) / args["attachment"]
            if not report.is_file():
                raise NotFoundError("no report with that name: make it first with render_report")
            if report.stat().st_size > MAX_ATTACHMENT:
                raise ValidationError("attachment too large", ["at most 20 MB"])
            attachment = (args["attachment"], report.read_bytes())
        subject = self._scrubber.text(
            args.get("subject")
            or (text.strip().splitlines() or [""])[0][:80]
            or "Message from Keel"
        )
        if mode == "confirm" and self.client not in {"cli", "ui"}:
            fingerprint = f"{name}\0{target}\0{subject}\0{text}\0{args.get('attachment', '')}"
            token = hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
            now = time.monotonic()
            self._pending = {k: t for k, t in self._pending.items() if t > now}
            if token not in self._pending:
                self._pending[token] = now + self.CONFIRM_SECONDS
                return {
                    "status": "preview",
                    "connector": name,
                    "to": target,
                    "text": text,
                    **({"subject": subject} if connector["kind"] == "email" else {}),
                    **({"attachment": args["attachment"]} if attachment else {}),
                    "next": "show this to the user; if they agree, call send_message again with the same arguments",
                }
            del self._pending[token]
        now = time.monotonic()
        while self._sent and now - self._sent[0] > 3600:
            self._sent.popleft()
        if len(self._sent) >= self.MAX_SENDS_PER_HOUR:
            raise ConflictError(
                f"send limit reached ({self.MAX_SENDS_PER_HOUR} per hour); try later"
            )
        reference = connector.get("secret_ref")
        secret = resolve(SecretRef.parse(reference)) if reference else None
        if secret:
            self._scrubber.learn(secret)
        if connector["kind"] == "telegram":
            chunks = send_telegram(connector, secret or "", address, text, attachment)
        elif connector["kind"] == "cliq":
            chunks = send_cliq(secret or "", text, attachment)
        else:
            chunks = send_email(connector, secret, address, subject, text, attachment)
        self._sent.append(now)
        return {
            "status": "sent",
            "connector": name,
            "to": target,
            "chunks": chunks,
            "redacted": text != args["text"],
        }

    def _tool_render_report(self, args: dict[str, Any]) -> dict[str, Any]:
        title = self._scrubber.text(args["title"])
        name = args.get("name") or f"{slug(title)}-{datetime.date.today().isoformat()}"
        file = f"{name}.pdf"
        markdown = self._scrubber.text(args["markdown"])
        own_title = markdown.lstrip().startswith("# ")  # do not print the title twice
        page = html_page(title, to_html(markdown), show_title=not own_title)
        destination = reports_dir(self.workspace.root) / file
        size = render_pdf(page, destination)
        root = project_dir(self.workspace)
        return {"name": file, "path": destination.relative_to(root).as_posix(), "bytes": size}

    def _tool_mark_verified(self, args: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspace
        collection = ws.get_collection(args["collection"])
        if "verified_commit" not in {f.name for f in collection.fields}:
            raise ConflictError(
                f"collection {collection.id} has no verified_commit field: run `keel preset tracker` to add it"
            )
        item = ws.get_item(collection.id, args["id"])
        paths = project_paths(ws)
        project = project_of_item(item, paths)
        if project is None:
            raise ConflictError(
                "this item is not tied to a project: set its project field, or give it a path inside a project folder"
            )
        commit = head(project_dir(ws) / paths[project])
        if commit is None:
            raise ConflictError(
                f"project {project} is not a git repository, so there is no commit to record"
            )
        updated = replace(
            item,
            fields={**item.fields, "verified_commit": commit},
            last_verified=datetime.date.today().isoformat(),
        )
        return item_view(ws.update_item(updated), collection)

    def _tool_move_item(self, args: dict[str, Any]) -> dict[str, Any]:
        collection = self.workspace.get_collection(args["collection"])
        self._guard_claim(collection.id, args["id"], args)
        move = self.workspace.move_through if args.get("through") else self.workspace.move
        moved = move(collection.id, args["id"], args["to_state"])
        return item_view(moved, collection)
