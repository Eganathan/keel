"""Generic importers: bring existing Markdown and JSON into a workspace. Read-only on the source.

Each importer builds items from a source, then `run_import` checks every one with the same rules as a normal
add (a dry run, the default) and writes only when asked. Nothing is overwritten unless asked; an item that is
already there and identical is reported as unchanged. Ids are derived from the content, so running an import
twice never makes duplicates. Anything specific to one person's layout belongs in a script that calls these.
"""

from __future__ import annotations

import hashlib
import json
import re
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from keel.errors import KeelError, ValidationError
from keel.ids import slug
from keel.model import FieldValue, Item
from keel.projects import PROJECTS, project_dir
from keel.store import Workspace

_CHECKBOX = re.compile(r"^- \[( |x|X)\] (.*)$")
TITLE_CAP = 90
DESCRIPTION_CAP = 300


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]  # noqa: S324 - an id suffix, not security


@dataclass
class ImportReport:
    applied: bool
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(
        default_factory=list
    )  # likely mistakes; they do not stop the import

    def lines(self) -> list[str]:
        mode = "applied" if self.applied else "dry run, nothing written (add --apply)"
        out = [
            f"import {mode}: {len(self.created)} to create, {len(self.updated)} to update, "
            f"{len(self.unchanged)} unchanged, {len(self.skipped)} already there, "
            f"{len(self.problems)} problem(s)"
        ]
        out += [f"  problem: {p}" for p in self.problems]
        out += [f"  warning: {w}" for w in self.warnings]
        return out


def run_import(
    workspace: Workspace,
    collection_id: str,
    candidates: Sequence[Item],
    *,
    apply: bool = False,
    overwrite: bool = False,
    warnings: Sequence[str] = (),
) -> ImportReport:
    report = ImportReport(applied=apply, warnings=list(warnings))
    existing = {i.id: i for i in workspace.list_items(collection_id)}
    seen: set[str] = set()
    pending: dict[
        str, Item
    ] = {}  # accepted by a dry run and not written: a later item may name one as its parent
    for item in candidates:
        if item.id in seen:
            report.problems.append(f"{item.id}: appears twice in this import")
            continue
        seen.add(item.id)
        try:
            if item.id in existing:
                stored = existing[item.id]
                if item.state_since is None:  # the importer gave no date: the stored one stands
                    item = replace(item, state_since=stored.state_since)
                if stored == item:
                    report.unchanged.append(item.id)
                elif not overwrite:
                    report.skipped.append(item.id)
                else:
                    workspace.check_item(item, keep_state=True, pending=pending)
                    if apply:
                        workspace.update_item(item, keep_state=True)
                    else:
                        pending[item.id] = item
                    report.updated.append(item.id)
            else:
                workspace.check_item(item, keep_state=True, pending=pending)
                if apply:
                    workspace.add_item(item, keep_state=True)
                else:
                    pending[item.id] = item
                report.created.append(item.id)
        except KeelError as error:
            report.problems.append(f"{item.id}: {error}")
    return report


def apply_defaults(
    items: Sequence[Item],
    *,
    state: str | None = None,
    fields: Mapping[str, FieldValue] | None = None,
) -> list[Item]:
    """The items with a state and constant fields given to every one (for example a bulk import of work that is
    already live). A state is kept as given, with no walk through the workflow; `run_import` checks it."""
    if state is None and not fields:
        return list(items)
    return [
        replace(
            item,
            state=state if state is not None else item.state,
            fields={**item.fields, **(fields or {})},
        )
        for item in items
    ]


def import_warnings(
    workspace: Workspace,
    collection_id: str,
    items: Sequence[Item],
    *,
    kind: str,
    project: str | None,
) -> list[str]:
    """Likely mistakes in an import that is otherwise valid, so a dry run can say so before anything is written."""
    warnings: list[str] = []
    defined = {f.name for f in workspace.get_collection(collection_id).fields}
    try:
        registered = len(workspace.list_items(PROJECTS))
    except KeelError:  # no projects collection in this workspace
        registered = 0
    if kind == "checklist" and project is None and registered and "project" in defined:
        warnings.append(
            f"this workspace has {registered} registered project{'s' if registered != 1 else ''}, but no "
            "--project was given: the items get no project and ids without a project prefix, so the briefing "
            "cannot group them (add --project NAME)"
        )
    linked = [i.path for i in items if i.path]
    base = project_dir(workspace)
    missing = [p for p in linked if not (base / p).exists()]
    if missing:
        warnings.append(
            f"{len(missing)} of {len(linked)} linked files do not exist relative to the folder that holds "
            ".keel, so the doctor will flag them. Paths are stored relative to --root (default: the imported "
            "folder): set --root to the folder that holds .keel. An id comes from the path, so importing again "
            "with another --root makes new items instead of fixing these"
        )
    return warnings


# -- Markdown checklist: "- [ ] text" and "- [x] text", nested lines belong to the bullet above ------------


@dataclass
class Entry:
    line: int
    done: bool
    first: str
    extra: list[str]


def parse_checklist(text: str) -> list[Entry]:
    entries: list[Entry] = []
    current: Entry | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        match = _CHECKBOX.match(raw)
        if match:
            current = Entry(number, match.group(1).lower() == "x", match.group(2).strip(), [])
            entries.append(current)
        elif not raw.strip():
            continue
        elif current is not None and raw[:1] in {" ", "\t"}:
            current.extra.append(raw.rstrip())
        else:
            current = None  # a heading or other text ends the bullet
    return entries


def make_title(first: str, cap: int = TITLE_CAP) -> str:
    """Up to the first colon or full stop (when that leaves a real phrase), without markdown marks, capped."""
    text = re.sub(r"\*\*|__|`", "", first).strip()
    cut = re.search(r": |\. ", text)
    head = text[: cut.start()] if cut and cut.start() >= 12 else text
    head = head.strip()
    if len(head) > cap:
        head = head[: cap - 1].rsplit(" ", 1)[0].rstrip(",;:- ") + "…"
    return head or text[:cap]


def checklist_items(
    workspace: Workspace, file: Path, collection_id: str, *, project: str | None = None
) -> list[Item]:
    collection = workspace.get_collection(collection_id)
    defined = {f.name for f in collection.fields}
    open_state = done_state = None
    if collection.workflow:
        workflow = workspace.get_workflow(collection.workflow)
        open_state = workflow.initial.id
        finals = [s.id for s in workflow.states if s.final]
        done_state = finals[0] if finals else workflow.states[-1].id
    items: list[Item] = []
    for entry in parse_checklist(file.read_text(encoding="utf-8")):
        if not entry.first:
            continue
        title = make_title(entry.first)
        description = "\n".join(
            [entry.first, *textwrap.dedent("\n".join(entry.extra)).splitlines()]
        )
        fields: dict[str, FieldValue] = {}
        if project and "project" in defined:
            fields["project"] = project
        if "source" in defined:
            fields["source"] = f"{file.name}:{entry.line}"
        prefix = f"{slug(project)}-" if project else ""
        items.append(
            Item(
                id=f"{prefix}{slug(title, 40)}-{_hash((project or '') + entry.first)}",
                collection=collection_id,
                title=title,
                description=description,
                fields=fields,
                state=done_state if entry.done else open_state,
            )
        )
    return items


# -- Markdown documents: one item per file, pointing at the file; the text stays in the file ---------------


def describe_markdown(text: str, fallback: str) -> tuple[str, str]:
    """(title, description): the first `# heading`, and the first plain paragraph after it."""
    lines = text.splitlines()
    title = fallback
    start = 0
    for index, line in enumerate(lines):
        heading = re.match(r"^#\s+(.*\S)\s*$", line)
        if heading:
            title, start = heading.group(1), index + 1
            break
    paragraph: list[str] = []
    for line in lines[start:]:
        plain = line.strip() and not re.match(r"^\s*(#|\||[-*+] |\d+\. |>|```)", line)
        if plain:
            paragraph.append(line.strip())
        elif paragraph:
            break
    description = " ".join(paragraph) or f"Document: {title}"
    if len(description) > DESCRIPTION_CAP:
        description = description[: DESCRIPTION_CAP - 1].rsplit(" ", 1)[0] + "…"
    return title, description


def docs_items(
    folder: Path, collection_id: str, *, root: Path | None = None, tag: str | None = None
) -> list[Item]:
    base = (root or folder).resolve()
    items: list[Item] = []
    used: set[str] = set()
    for path in sorted(folder.rglob("*.md")):
        relative = path.resolve().relative_to(base).as_posix()
        title, description = describe_markdown(
            path.read_text(encoding="utf-8", errors="replace"), path.stem
        )
        tags = [*path.relative_to(folder).parts[:-1], *([tag] if tag else [])]
        item_id = slug(relative.removesuffix(".md"), 60)
        if item_id in used:
            item_id = f"{item_id[:53]}-{_hash(relative)}"
        used.add(item_id)
        items.append(
            Item(
                id=item_id,
                collection=collection_id,
                title=title,
                description=description,
                path=relative,
                tags=tuple(dict.fromkeys(tags)),
            )
        )
    return items


# -- JSON list: one item per object, with the keys mapped by the caller -------------------------------------


def json_items(
    file: Path,
    collection_id: str,
    *,
    id_key: str,
    title_key: str,
    description_key: str | None = None,
    url_key: str | None = None,
    path_key: str | None = None,
    field_keys: Mapping[str, str] | None = None,
) -> list[Item]:
    data: Any = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValidationError("the JSON file must hold a list of objects")
    items: list[Item] = []
    for row in data:
        title = str(row.get(title_key) or row.get(id_key) or "").strip()
        if not title or not row.get(id_key):
            raise ValidationError(
                "every object needs the id and title keys", [str(row.get(id_key))]
            )
        description = str(row.get(description_key) or title) if description_key else title
        fields: dict[str, FieldValue] = {}
        for source, dest in (field_keys or {}).items():
            value = row.get(source)
            if isinstance(value, str | int | float) and not isinstance(value, bool):
                fields[dest] = value
        items.append(
            Item(
                id=slug(str(row[id_key])),
                collection=collection_id,
                title=title,
                description=description,
                url=str(row[url_key]) if url_key and row.get(url_key) else None,
                path=str(row[path_key]) if path_key and row.get(path_key) else None,
                fields=fields,
            )
        )
    return items


# -- a browser's exported bookmarks (the Netscape bookmark file every browser can export) ----------------------

MAX_BOOKMARKS = 2000


@dataclass(frozen=True)
class Bookmark:
    folder: str  # the folder path, "Stores / Beta" for a nested one; empty at the top
    title: str
    url: str


class _BookmarkParser(HTMLParser):
    """Walks `<DL>` lists: a `<H3>` names the folder opened by the next `<DL>`; an `<A HREF>` is a bookmark."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str | None] = []
        self.pending: str | None = None
        self.found: list[Bookmark] = []
        self._tag: str | None = None
        self._text = ""
        self._href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h3", "a"}:
            self._tag, self._text = tag, ""
            self._href = dict(attrs).get("href") or "" if tag == "a" else ""
        elif tag == "dl":
            self.stack.append(self.pending)
            self.pending = None

    def handle_data(self, data: str) -> None:
        if self._tag:
            self._text += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "dl" and self.stack:
            self.stack.pop()
        elif tag == self._tag:
            text = " ".join(self._text.split())
            if tag == "h3":
                self.pending = text
            elif self._href:
                folder = " / ".join(name for name in self.stack if name)
                self.found.append(Bookmark(folder, text, self._href.strip()))
            self._tag = None


def parse_bookmarks(path: Path) -> list[Bookmark]:
    parser = _BookmarkParser()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    if not parser.found:
        raise ValueError("no bookmarks found: export them from your browser as an HTML file")
    return parser.found[:MAX_BOOKMARKS]


def _web(url: str) -> bool:
    return urlparse(url).scheme in {"http", "https"} and bool(urlparse(url).hostname)


def bookmark_warnings(path: Path) -> list[str]:
    skipped = sum(1 for b in parse_bookmarks(path) if not _web(b.url))
    if not skipped:
        return []
    noun = "bookmark is not a web address" if skipped == 1 else "bookmarks are not web addresses"
    return [
        f"{skipped} {noun} (a script or a local file) and {'was' if skipped == 1 else 'were'} left out"
    ]


def bookmarks_items(path: Path, collection_id: str) -> list[Item]:
    """Folders become groups (items with no address) and bookmarks become links inside them; a nested folder is
    flattened into one group named by its path. Ids come from the title and address, so importing again changes
    nothing. Only http and https addresses are imported."""
    items: list[Item] = []
    groups: dict[str, str] = {}
    for mark in parse_bookmarks(path):
        if not _web(mark.url):
            continue
        parent = None
        if mark.folder:
            if mark.folder not in groups:
                groups[mark.folder] = slug(mark.folder, 40) + "-" + _hash(mark.folder)
                items.append(
                    Item(
                        id=groups[mark.folder],
                        collection=collection_id,
                        title=make_title(mark.folder),
                        description=f"Imported from your bookmarks: {mark.folder}",
                    )
                )
            parent = groups[mark.folder]
        host = urlparse(mark.url).hostname or mark.url
        items.append(
            Item(
                id=slug(mark.title or host, 32) + "-" + _hash(f"{mark.folder}\0{mark.url}"),
                collection=collection_id,
                title=make_title(mark.title or host),
                description=f"Bookmark: {host}",
                url=mark.url,
                parent=parent,
            )
        )
    return items
