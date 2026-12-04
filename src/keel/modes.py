"""Modes: named ways of working (plan, review, audit, ...) defined once and delivered to every agent.

A mode is a Markdown file: a short frontmatter (`title` and `description` are required; `tier`, `tools`, `context`
and `rules` are optional) and a body of instructions. One rule governs everything here: **your file wins, and Keel
only rewrites what it generated.**

- Built-in modes live in the package (`keel.modes_builtin`), not in the workspace. Nothing is copied until a person
  forks one, so a new release improves them with nothing to overwrite.
- A person's modes are files in `.keel/modes/<id>.md`. Keel never rewrites them. A file with a built-in's id shadows
  the built-in. A fork records `based_on: <id>@<release>` and `base_sha`, so Keel can say "the built-in changed
  since you forked" and show the diff; the person adopts it or keeps theirs.
- A mode may only *narrow* what an agent does (`tier`, `tools`); it never grants anything.
- Outputs are derived and stamped (`keel.stamp`): Claude Code commands in `.claude/commands/<id>.md`, a short
  section in `AGENTS.md`, and MCP prompts (served live, see `keel.mcp_server`). A generated file a person edited is
  kept; a file a person wrote under a name Keel would generate is skipped; nothing is ever deleted.
- An agent may only *propose* a mode (`draft_mode`): the draft waits in `.keel/modes/.drafts/` and is not active
  until a person approves it in the web UI or with `keel modes approve`.
"""

from __future__ import annotations

import datetime
import difflib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from keel import __version__, modes_builtin
from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.stamp import content_sha, read_stamp, stamp
from keel.toolspec import load_specs

ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
CONTEXT_REF = re.compile(r"^[a-z0-9][a-z0-9-]*(/[a-z0-9][a-z0-9-]*)?$")
TIERS = (
    "read",
    "write",
)  # a mode's `tier` is the highest tool tier it may use; outbound is never named
MAX_BODY = 8000
MAX_RULES = 10
MAX_CONTEXT = 10
MCP_SERVER = "keel"  # the name Claude Code shows MCP tools under: mcp__<server>__<tool>
NATIVE_WRITE_TOOLS = ("Edit", "Write", "NotebookEdit")
NONE_MARKER = ".none"  # a person chose not to generate mode outputs: the setup step is settled
SECTION_BEGIN = "<!-- keel-modes:begin -->"
SECTION_END = "<!-- keel-modes:end -->"


@dataclass(frozen=True)
class Mode:
    id: str
    title: str
    description: str
    body: str
    tier: str | None = None
    tools: tuple[str, ...] = ()
    context: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()
    based_on: str | None = None  # "<id>@<release>" on a fork
    base_sha: str | None = None  # the built-in's fingerprint when it was forked
    proposed_by: str | None = None  # on a draft: who proposed it
    source: str = "builtin"  # builtin, yours, forked, draft
    changed: bool = False  # a fork whose built-in has changed since

    @property
    def command(self) -> str:
        return self.id


# -- the file format ---------------------------------------------------------------------------------------------


def _split(text: str) -> tuple[dict[str, Any], str]:
    """The frontmatter and the body of a mode file. A list is `a, b` on one line or `- item` lines below the key."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValidationError("a mode file starts with a --- frontmatter block")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValidationError("the frontmatter of a mode file is not closed with ---") from None
    values: dict[str, Any] = {}
    key: str | None = None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue  # blank lines and comments
        if key is not None and line.lstrip().startswith("- "):
            values.setdefault(key, [])
            if isinstance(values[key], list):
                values[key].append(line.lstrip()[2:].strip())
            continue
        name, sep, value = line.partition(":")
        if not sep or not name.strip() or name.startswith((" ", "\t")):
            raise ValidationError(
                f"a frontmatter line must look like key: value ({line.strip()!r})"
            )
        key = name.strip().lower()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        values[key] = value if value else []
    return values, "\n".join(lines[end + 1 :]).strip("\n")


def _list(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [part for part in value.strip("[]").split(",")]
    return tuple(str(v).strip() for v in value if str(v).strip())


def _text(values: dict[str, Any], key: str) -> str:
    value = values.get(key, "")
    return " ".join(value).strip() if isinstance(value, list) else str(value).strip()


def parse(mode_id: str, text: str, source: str = "yours") -> Mode:
    """A mode from the text of its file. Raises ValidationError, with the reason, when it is not valid."""
    if not ID.match(mode_id):
        raise ValidationError("a mode id uses lowercase letters, digits and dashes (at most 41)")
    values, body = _split(text)
    title, description = _text(values, "title"), _text(values, "description")
    if not title or len(title) > 80:
        raise ValidationError("a mode needs a title of at most 80 characters")
    if not description or len(description) > 300:
        raise ValidationError("a mode needs a description of at most 300 characters")
    if len(body) > MAX_BODY:
        raise ValidationError(f"the instructions are longer than {MAX_BODY} characters")
    tier = _text(values, "tier") or None
    if tier is not None and tier not in TIERS:
        raise ValidationError(f"tier must be one of: {', '.join(TIERS)}")
    tools = _list(values.get("tools", []))
    unknown = [t for t in tools if t not in load_specs()]
    if unknown:
        raise ValidationError(f"unknown tool(s) in tools: {', '.join(unknown)}")
    context = _list(values.get("context", []))
    if len(context) > MAX_CONTEXT or not all(CONTEXT_REF.match(c) for c in context):
        raise ValidationError(
            f"context lists at most {MAX_CONTEXT} references, each a collection or collection/id"
        )
    rules = _list(values.get("rules", []))
    if len(rules) > MAX_RULES or any(len(r) > 240 for r in rules):
        raise ValidationError(f"at most {MAX_RULES} rules of at most 240 characters each")
    return Mode(
        mode_id,
        title,
        description,
        body,
        tier,
        tools,
        context,
        rules,
        _text(values, "based_on") or None,
        _text(values, "base_sha") or None,
        _text(values, "proposed_by") or None,
        source,
    )


def to_text(mode: Mode) -> str:
    """The file text of a mode (frontmatter, then the instructions)."""

    def one(text: str) -> str:  # a value stays on one line
        return " ".join(text.split())

    lines = [f"title: {one(mode.title)}", f"description: {one(mode.description)}"]
    if mode.tier:
        lines.append(f"tier: {mode.tier}")
    if mode.tools:
        lines.append(f"tools: {', '.join(mode.tools)}")
    if mode.context:
        lines.append(f"context: {', '.join(mode.context)}")
    if mode.rules:
        lines += ["rules:", *[f"  - {one(r)}" for r in mode.rules]]
    if mode.based_on:
        lines.append(f"based_on: {mode.based_on}")
    if mode.base_sha:
        lines.append(f"base_sha: {mode.base_sha}")
    if mode.proposed_by:
        lines.append(f"proposed_by: {one(mode.proposed_by)}")
    return "---\n" + "\n".join(lines) + "\n---\n" + mode.body.strip("\n") + "\n"


# -- finding modes -----------------------------------------------------------------------------------------------


def modes_dir(root: Path) -> Path:
    return root / "modes"


def drafts_dir(root: Path) -> Path:
    return modes_dir(root) / ".drafts"


def builtin_mode(mode_id: str) -> Mode:
    text = modes_builtin.BUILTIN.get(mode_id)
    if text is None:
        raise NotFoundError(f"there is no built-in mode {mode_id!r}")
    return parse(mode_id, text, "builtin")


def builtin_ids() -> list[str]:
    return list(modes_builtin.BUILTIN)


def _fingerprint(mode: Mode) -> str:
    return content_sha(to_text(replace(mode, based_on=None, base_sha=None, proposed_by=None)))


def _mark(mode: Mode) -> Mode:
    """A user's file, marked as a fork (and whether its built-in moved on) when it says what it is based on."""
    if not mode.based_on:
        return mode
    base = mode.based_on.partition("@")[0]
    if base not in modes_builtin.BUILTIN:
        return replace(mode, source="forked")
    now = _fingerprint(builtin_mode(base))
    return replace(
        mode, source="forked", changed=mode.base_sha is not None and mode.base_sha != now
    )


@dataclass(frozen=True)
class Problem:
    id: str
    message: str


def load_all(root: Path) -> tuple[list[Mode], list[Problem]]:
    """Every mode: the built-ins, then the person's files (which win over a built-in with the same id). A file that
    cannot be read is reported as a problem and the built-in of that id, if any, stays in use."""
    found: dict[str, Mode] = {mode_id: builtin_mode(mode_id) for mode_id in builtin_ids()}
    problems: list[Problem] = []
    folder = modes_dir(root)
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        try:
            found[path.stem] = _mark(parse(path.stem, path.read_text(encoding="utf-8")))
        except (ValidationError, UnicodeDecodeError) as error:
            problems.append(Problem(path.stem, str(error)))
    return sorted(found.values(), key=lambda m: (m.source == "builtin", m.id)), problems


def get(root: Path, mode_id: str) -> Mode:
    for mode in load_all(root)[0]:
        if mode.id == mode_id:
            return mode
    raise NotFoundError(f"there is no mode {mode_id!r}; `keel modes` lists them")


def listing(root: Path) -> list[dict[str, Any]]:
    """A summary of each mode, for a person or an agent."""
    rows = []
    for mode in load_all(root)[0]:
        rows.append(
            {
                "id": mode.id,
                "title": mode.title,
                "description": mode.description,
                "source": mode.source,
                "tier": mode.tier,
                "built_in_changed": mode.changed,
            }
        )
    return rows


def _user_path(root: Path, mode_id: str) -> Path:
    if not ID.match(mode_id):
        raise ValidationError("a mode id uses lowercase letters, digits and dashes (at most 41)")
    return modes_dir(root) / f"{mode_id}.md"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".tmp-{path.name}")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _keep_copy(root: Path, path: Path) -> Path | None:
    """Before a file of the person's is replaced (only by their own approval), keep the old one."""
    if not path.is_file():
        return None
    stamped = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%f")
    copy = modes_dir(root) / ".history" / f"{path.stem}-{stamped}.md"
    _write(copy, path.read_text(encoding="utf-8"))
    return copy


# -- new, fork, diff, adopt --------------------------------------------------------------------------------------


def scaffold(mode_id: str) -> str:
    return (
        f"---\ntitle: {mode_id.replace('-', ' ').title()}\ndescription: One line: when to use this mode\n"
        "# tier: read          # the most an agent may do here: read or write (leave out for no limit)\n"
        "# tools: briefing, search   # or name the Keel tools this mode may use\n"
        "# context: docs       # collections or collection/id to load with the mode\n"
        "# rules:\n#   - A rule the agent must follow\n---\n"
        "1. First step.\n2. Second step.\n"
    )


def new(root: Path, mode_id: str) -> Path:
    """Create `.keel/modes/<id>.md` from a scaffold. Never replaces a file."""
    path = _user_path(root, mode_id)
    if path.exists():
        raise ConflictError(f"{path.name} already exists; edit it instead")
    _write(path, scaffold(mode_id))
    return path


def fork(root: Path, mode_id: str) -> Path:
    """Copy a built-in to `.keel/modes/<id>.md`, recording what it is based on. From then on it is the person's."""
    path = _user_path(root, mode_id)
    if path.exists():
        raise ConflictError(f"{path.name} already exists; it already shadows the built-in")
    base = builtin_mode(mode_id)
    forked = replace(base, based_on=f"{mode_id}@{__version__}", base_sha=_fingerprint(base))
    _write(path, to_text(forked))
    return path


def diff(root: Path, mode_id: str) -> str:
    """What differs between a fork and the built-in it was based on, as it is now. Empty when they match."""
    mode = get(root, mode_id)
    if mode.source != "forked":
        raise ValidationError(f"{mode_id!r} is not a fork of a built-in mode")
    base = to_text(replace(builtin_mode(mode_id), based_on=None, base_sha=None))
    mine = to_text(replace(mode, based_on=None, base_sha=None, source="yours"))
    return "".join(
        difflib.unified_diff(
            base.splitlines(keepends=True),
            mine.splitlines(keepends=True),
            fromfile=f"{mode_id} (built-in, Keel {__version__})",
            tofile=f"{mode_id} (yours)",
        )
    )


def acknowledge(root: Path, mode_id: str) -> None:
    """Keep the fork as it is and stop reporting the built-in's change: record the built-in as seen."""
    mode = get(root, mode_id)
    if mode.source != "forked" or mode.based_on is None:
        raise ValidationError(f"{mode_id!r} is not a fork of a built-in mode")
    base = builtin_mode(mode.based_on.partition("@")[0])
    seen = replace(mode, based_on=f"{base.id}@{__version__}", base_sha=_fingerprint(base))
    _write(_user_path(root, mode_id), to_text(replace(seen, source="yours", changed=False)))


def adopt(root: Path, mode_id: str) -> Path | None:
    """Replace a fork with the current built-in (a person's choice); the old file is kept in `.history/`."""
    mode = get(root, mode_id)
    if mode.source != "forked" or mode.based_on is None:
        raise ValidationError(f"{mode_id!r} is not a fork of a built-in mode")
    path = _user_path(root, mode_id)
    copy = _keep_copy(root, path)
    base = builtin_mode(mode.based_on.partition("@")[0])
    forked = replace(base, based_on=f"{base.id}@{__version__}", base_sha=_fingerprint(base))
    _write(path, to_text(forked))
    return copy


def save(root: Path, mode_id: str, text: str) -> Mode:
    """Write a person's own file (the web UI's Save). The text must be a valid mode."""
    mode = parse(mode_id, text)
    _write(_user_path(root, mode_id), text if text.endswith("\n") else text + "\n")
    return _mark(mode)


# -- what a mode lets an agent do, and the text an agent is given -----------------------------------------------


def allowed_tools(mode: Mode) -> list[str] | None:
    """The Keel tools the mode allows, or None when it does not narrow them. It can only remove tools."""
    if mode.tier is None and not mode.tools:
        return None
    specs = load_specs()
    names = set(mode.tools) if mode.tools else set(specs)
    if mode.tier is not None:
        ranks = {"read": 0, "write": 1, "outbound": 2}
        names = {n for n in names if ranks[specs[n].tier] <= ranks[mode.tier]}
    return sorted(names)


def instructions(mode: Mode) -> str:
    """The text an agent is given for a mode, the same in every output."""
    parts = [f"# {mode.title}", mode.description, mode.body]
    if mode.rules:
        parts.append("## Rules\n" + "\n".join(f"- {r}" for r in mode.rules))
    allowed = allowed_tools(mode)
    limits = []
    if allowed is not None:
        limits.append(
            "In this mode use only these Keel tools: " + (", ".join(allowed) or "none") + "."
        )
    if mode.tier == "read":
        limits.append("Do not edit files.")
    if limits:
        parts.append("## Limits\n" + " ".join(limits))
    return "\n\n".join(p for p in parts if p).strip() + "\n"


def prompt_name(mode_id: str) -> str:
    """The MCP prompt name of a mode."""
    return f"mode-{mode_id}"


# -- generated outputs -------------------------------------------------------------------------------------------


def _quote(text: str) -> str:
    return json.dumps(
        " ".join(text.split()), ensure_ascii=False
    )  # a JSON string is a valid YAML scalar


def command_text(mode: Mode) -> str:
    """A Claude Code project command (`.claude/commands/<id>.md`), stamped.

    Frontmatter: `description`, and for a mode that narrows, `disallowed-tools` (Claude Code removes those tools
    from the command's turn). Never `allowed-tools`: that pre-approves tools and would widen, not narrow."""
    head = [f"description: {_quote(mode.description)}", "argument-hint: [what to work on]"]
    allowed = allowed_tools(mode)
    if allowed is not None:
        blocked = [f"mcp__{MCP_SERVER}__{n}" for n in sorted(load_specs()) if n not in allowed]
        if mode.tier == "read":
            blocked += list(NATIVE_WRITE_TOOLS)
        if blocked:
            head.append(f"disallowed-tools: {' '.join(blocked)}")
    body = f"---\n{chr(10).join(head)}\n---\n\n{instructions(mode)}\nRequest: $ARGUMENTS\n"
    return stamp(body)


def _section_body(all_modes: list[Mode]) -> str:
    lines = [
        "## Modes (Keel)",
        "",
        "Ways of working defined once in `.keel/modes/` and the Keel package. Call `list_modes`, then `get_mode` for the",
        "one asked for, and follow it. A mode can only narrow what you do. Propose a new one with `draft_mode`; it is",
        "inactive until a person approves it.",
        "",
    ]
    lines += [f"- `{m.id}`: {m.description}" for m in all_modes]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Output:
    label: str
    path: Path
    kind: str  # command or section
    proposed: str  # the whole file (command) or the text between the markers (section)
    state: str  # missing, current, stale, edited, yours


@dataclass(frozen=True)
class Result:
    output: Output
    action: str


def _state(current: str | None, proposed: str) -> str:
    if current is None:
        return "missing"
    mine = read_stamp(current)
    if mine is None:
        return "yours"
    if not mine.intact:
        return "edited"
    wanted = read_stamp(proposed)
    return "stale" if wanted is not None and wanted.sha != mine.sha else "current"


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError):
        return ""  # unreadable: not ours, never touched


def _section(text: str | None) -> tuple[str | None, bool]:
    """The text between the section markers of AGENTS.md, and whether the markers are intact (both or neither)."""
    if text is None:
        return None, True
    start, end = text.find(SECTION_BEGIN), text.find(SECTION_END)
    if start == -1 and end == -1:
        return None, True
    if start == -1 or end == -1 or end < start:
        return None, False
    return text[start + len(SECTION_BEGIN) : end].strip("\n") + "\n", True


def plan_outputs(project: Path, root: Path) -> list[Output]:
    """The generated files for the project's current modes, with the state of each on disk. Nothing is written."""
    all_modes = load_all(root)[0]
    outputs = []
    for mode in all_modes:
        path = project / ".claude" / "commands" / f"{mode.id}.md"
        proposed = command_text(mode)
        outputs.append(
            Output(
                f"Claude command /{mode.id}",
                path,
                "command",
                proposed,
                _state(_read(path), proposed),
            )
        )
    path = project / "AGENTS.md"
    text = _read(path)
    inner, intact = _section(text)
    proposed = stamp(_section_body(all_modes))
    state = _state(inner, proposed) if intact else "yours"
    outputs.append(Output("AGENTS.md modes section", path, "section", proposed, state))
    return outputs


def _write_section(path: Path, proposed: str) -> None:
    block = f"{SECTION_BEGIN}\n{proposed}{SECTION_END}\n"
    existing = _read(path) or ""
    start, end = existing.find(SECTION_BEGIN), existing.find(SECTION_END)
    if start == -1 and end == -1:
        text = (existing.rstrip("\n") + "\n\n" if existing.strip() else "") + block
    else:
        text = existing[:start] + block.rstrip("\n") + existing[end + len(SECTION_END) :]
    _write(path, text)


def apply_outputs(
    project: Path, root: Path, *, create: bool, dry_run: bool, quiet_when_unused: bool = False
) -> list[Result]:
    """Generate the outputs. Missing ones are created only with `create`; stale ones are refreshed; an edited one is
    kept; a file a person wrote is skipped. Never deletes. With `quiet_when_unused`, say nothing at all when no
    output was ever generated here (the refresh that runs with every upgrade)."""
    outputs = plan_outputs(project, root)
    if quiet_when_unused and all(o.state in {"missing", "yours"} for o in outputs):
        return []
    results = []
    for out in outputs:
        if out.state == "missing" and not create:
            continue
        if out.state in {"missing", "stale"}:
            if not dry_run:
                if out.kind == "section":
                    _write_section(out.path, out.proposed)
                else:
                    _write(out.path, out.proposed)
            verb = "create" if out.state == "missing" else "update"
            action = f"would {verb}" if dry_run else f"{verb}d"
        elif out.state == "current":
            action = "up to date"
        elif out.state == "edited":
            action = "kept (edited by hand; edit the mode instead)"
        else:
            action = "skipped (yours: Keel does not overwrite a file you wrote)"
        results.append(Result(out, action))
    return results


# -- drafts: an agent proposes, a person approves ----------------------------------------------------------------


def save_draft(root: Path, mode_id: str, fields: dict[str, Any], proposed_by: str) -> Path:
    """Store a proposed mode as a pending draft. It is not active, and an agent has no way to make it so."""
    if not ID.match(mode_id):
        raise ValidationError("a mode id uses lowercase letters, digits and dashes (at most 41)")
    candidate = Mode(
        mode_id,
        " ".join(str(fields.get("title", "")).split()),
        " ".join(str(fields.get("description", "")).split()),
        str(fields.get("body", "")).strip("\n"),
        fields.get("tier") or None,
        tuple(fields.get("tools") or ()),
        tuple(fields.get("context") or ()),
        tuple(fields.get("rules") or ()),
        proposed_by=proposed_by,
        source="draft",
    )
    text = to_text(candidate)
    parse(mode_id, text, "draft")  # validates
    path = drafts_dir(root) / f"{mode_id}.md"
    _write(path, text)
    return path


def list_drafts(root: Path) -> list[Mode]:
    folder = drafts_dir(root)
    drafts = []
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        try:
            draft = parse(path.stem, path.read_text(encoding="utf-8"), "draft")
        except (ValidationError, UnicodeDecodeError):
            continue
        drafts.append(draft)
    return drafts


def _draft_path(root: Path, mode_id: str) -> Path:
    path = drafts_dir(root) / f"{mode_id}.md" if ID.match(mode_id) else None
    if path is None or not path.is_file():
        raise NotFoundError(f"there is no pending draft {mode_id!r}")
    return path


def _file_away(root: Path, path: Path, outcome: str) -> None:
    """A decided draft is moved aside, not deleted."""
    stamped = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%f")
    target = drafts_dir(root) / f".{outcome}" / f"{path.stem}-{stamped}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    path.replace(target)


def approve(root: Path, mode_id: str, text: str | None = None) -> Path:
    """A person approves a draft (optionally after editing its text): it becomes `.keel/modes/<id>.md`. A file
    already there is kept in `.history/` first."""
    path = _draft_path(root, mode_id)
    final = path.read_text(encoding="utf-8") if text is None else text
    draft = parse(mode_id, final)
    final = to_text(replace(draft, proposed_by=None))
    target = _user_path(root, mode_id)
    _keep_copy(root, target)
    _write(target, final)
    _file_away(root, path, "approved")
    return target


def reject(root: Path, mode_id: str) -> None:
    _file_away(root, _draft_path(root, mode_id), "rejected")
