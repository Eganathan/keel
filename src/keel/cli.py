"""The `keel` command. Reads and writes go through the same Toolbox the MCP server uses, so a person at the
terminal and an agent get the same checks, the same masking and the same audit trail (client "cli")."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from keel import __version__
from keel.agents import agents_md_block, apply_block, skill_text
from keel.doctor import diagnose
from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.importers import (
    ImportReport,
    checklist_items,
    docs_items,
    json_items,
    run_import,
)
from keel.model import Collection
from keel.presets import install_tracker
from keel.store import Workspace, find_workspace
from keel.tools import Audit, Toolbox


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keel", description="Keel: agent-ready project workspaces."
    )
    parser.add_argument("--version", action="version", version=f"keel {__version__}")
    common, readable = _common(), _readable()
    commands = parser.add_subparsers(dest="command")

    init = commands.add_parser("init", help="create a workspace (default folder: .keel)")
    init.add_argument("path", nargs="?", default=".keel")
    init.add_argument("--name", help="workspace name (default: the project folder's name)")
    init.add_argument(
        "--preset",
        choices=["tracker"],
        help="install todos, RCAs, releases, changelog, projects and docs",
    )
    init.add_argument(
        "--dod",
        action="store_true",
        help="with the preset: a todo needs a changelog entry to reach testing",
    )

    commands.add_parser("context", parents=[common, readable], help="what the workspace holds")
    commands.add_parser("collections", parents=[common, readable], help="list the collections")

    lst = commands.add_parser(
        "list", parents=[common, readable], help="list the items of a collection"
    )
    lst.add_argument("collection")
    lst.add_argument("--state")
    lst.add_argument("--parent")
    lst.add_argument("--limit", type=int, default=50)

    show = commands.add_parser("show", parents=[common, readable], help="show one item")
    show.add_argument("collection")
    show.add_argument("id")

    find = commands.add_parser("search", parents=[common, readable], help="search all collections")
    find.add_argument("query", nargs="+")
    find.add_argument("--collection")
    find.add_argument("--limit", type=int, default=20)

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

    move = commands.add_parser(
        "move", parents=[common, readable], help="move an item to another state"
    )
    move.add_argument("collection")
    move.add_argument("id")
    move.add_argument("state")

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
    chk = kinds.add_parser(
        "checklist", parents=[common, shared], help="a Markdown file of - [ ] / - [x] bullets"
    )
    chk.add_argument("file")
    chk.add_argument("--project", help="stored in the item's project field, and part of its id")
    docs = kinds.add_parser(
        "docs", parents=[common, shared], help="a folder of Markdown files, one item per file"
    )
    docs.add_argument("folder")
    docs.add_argument(
        "--root", help="paths are stored relative to this folder (default: the folder itself)"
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

    doctor = commands.add_parser(
        "doctor", parents=[common, readable], help="check the workspace files for problems"
    )
    doctor.add_argument("--strict", action="store_true", help="exit 1 on warnings as well")

    agent = commands.add_parser(
        "init-agent",
        parents=[common],
        help="print, or write, instructions that tell an AI agent how to use this workspace",
    )
    agent.add_argument(
        "--write",
        choices=["skill", "agents-md", "all"],
        help="skill: .claude/skills/keel/SKILL.md; agents-md: a marked block in AGENTS.md "
        "(without --write the text is only printed)",
    )
    agent.add_argument("--dir", help="the project folder to write into (default: the workspace's)")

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


def _item_lines(item: dict[str, Any]) -> list[str]:
    state = f"  [{item['state']}]" if "state" in item else ""
    lines = [
        f"{item['collection']}/{item['id']}{state}",
        f"  title:       {item['title']}",
        f"  description: {item['description']}",
    ]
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


def _list_lines(data: dict[str, Any]) -> list[str]:
    rows = []
    for i in data["items"]:
        state = f"[{i['state']}]  " if "state" in i else ""
        rows.append(f"{i['id']}  {state}{i['title']}")
    if data["truncated"]:
        rows.append(f"... {data['total'] - len(data['items'])} more (use --limit)")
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
    if args.preset == "tracker":
        install_tracker(workspace, definition_of_done=args.dod)
    suffix = " with the tracker preset" if args.preset else ""
    print(f"created workspace {name!r} in {path}{suffix}")
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    workspace = _resolve_workspace(args.workspace)
    if args.kind == "checklist":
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
    report: ImportReport = run_import(
        workspace, args.collection, candidates, apply=args.apply, overwrite=args.overwrite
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


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = diagnose(_workspace_folder(args.workspace))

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


def _cmd_init_agent(args: argparse.Namespace) -> int:
    if not args.write:
        print(agents_md_block(), end="")
        return 0
    if args.dir:
        project = Path(args.dir)
    else:
        folder = _workspace_folder(args.workspace)
        project = folder.parent if folder.name == ".keel" else folder
    if args.write in {"skill", "all"}:
        skill = project / ".claude" / "skills" / "keel" / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(skill_text(), encoding="utf-8")
        print(f"wrote {skill}")
    if args.write in {"agents-md", "all"}:
        target = project / "AGENTS.md"
        current = target.read_text(encoding="utf-8") if target.is_file() else ""
        try:
            target.write_text(apply_block(current, agents_md_block()), encoding="utf-8")
        except ValueError as error:
            raise ConflictError(str(error)) from error
        print(f"updated {target}")
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    try:
        from keel.mcp_server import run
    except ImportError:
        print("keel mcp needs the MCP library: pip install 'keelhq[mcp]'", file=sys.stderr)
        return 2
    run(_resolve_workspace(args.workspace).root, read_only=args.read_only)
    return 0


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
    elif args.command == "list":
        params: dict[str, Any] = {"collection": args.collection, "limit": args.limit}
        if args.state:
            params["state"] = args.state
        if args.parent:
            params["parent"] = args.parent
        _emit(box.call("list_items", params), args.json, _list_lines)
    elif args.command == "show":
        data = box.call("get_item", {"collection": args.collection, "id": args.id})
        _emit(data, args.json, _item_lines)
    elif args.command == "search":
        params = {"query": " ".join(args.query), "limit": args.limit}
        if args.collection:
            params["collection"] = args.collection
        _emit(box.call("search", params), args.json, _search_lines)
    elif args.command == "add":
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
    else:  # move
        data = box.call(
            "move_item", {"collection": args.collection, "id": args.id, "to_state": args.state}
        )
        _emit(data, args.json, _item_lines)
    return 0


_HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "init": _cmd_init,
    "import": _cmd_import,
    "delete": _cmd_delete,
    "mcp": _cmd_mcp,
    "doctor": _cmd_doctor,
    "init-agent": _cmd_init_agent,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        return _HANDLERS.get(args.command, _cmd_with_toolbox)(args)
    except KeelError as error:
        print(f"keel: {error}", file=sys.stderr)
        return 1
