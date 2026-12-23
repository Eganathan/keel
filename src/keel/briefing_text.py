"""The briefing as text, with an optional token budget.

Every line carries a priority (see `PRIORITIES`); with a budget, the lowest-priority classes are left out first, so
what an agent needs most (in-flight work, what is pending, health) is the last to go. The order is one dictionary:
reorder it, or give a new kind of line its own class, and nothing else changes. Without a budget the text is the
full briefing, unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from keel import smriti

# Lower is kept longer. The header and in-flight work are never left out.
PRIORITIES: dict[str, int] = {
    "header": 0,
    "in-flight": 1,
    "memory": 2,  # Smriti: what the owner wants kept in mind
    "attention": 2,  # onboarding, housekeeping, health
    "open": 3,
    "projects": 4,
    "reference": 4,  # where things are: static context, the first to go under a budget
    "done": 5,
}
STALE_SHOWN = 3  # stale docs named in the briefing; the rest are a count
NEWS_SHOWN = 4  # what's-new notes shown once after an upgrade; `keel whats-new` has them all
CHARS_PER_TOKEN = 4  # an estimate that needs no tokenizer; close enough to budget with


def estimate_tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


@dataclass
class _Line:
    text: str
    priority: int


@dataclass
class _Block:
    """A heading (shown only if something under it is) and the lines under it."""

    heading: list[str] = field(default_factory=list)
    lines: list[_Line] = field(default_factory=list)


def _clip(title: str) -> str:
    return title if len(title) <= 80 else title[:79] + "…"


def _blocks(data: dict[str, Any]) -> list[_Block]:
    scope = data["scope"]
    if scope["project"]:
        origin = " (from the current folder)" if scope["inferred"] else ""
        where = f"project {scope['project']}{origin}"
    else:
        where = "all projects"
    blocks = [_Block([], [_Line(f"Keel: {data['workspace']}, {where}", PRIORITIES["header"])])]

    for section in data["collections"]:
        if not any(s["count"] for s in section["states"]) and not section.get("unassigned"):
            continue
        block = _Block(["", section["title"]])
        for state in section["states"]:
            priority = PRIORITIES[state["kind"]]
            shown = state.get("items", [])
            if state["kind"] == "done" or not shown:
                if state["count"]:
                    block.lines.append(_Line(f"  {state['title']}: {state['count']}", priority))
                continue
            block.lines.append(_Line(f"  {state['title']} ({state['count']})", priority))
            for item in shown:
                held = f" (claimed by {item['claimed_by']})" if item.get("claimed_by") else ""
                last = f" | last note: {item['note']}" if item.get("note") else ""
                last += f" | {item['git']}" if item.get("git") else ""
                block.lines.append(
                    _Line(f"    {item['id']}: {_clip(item['title'])}{held}{last}", priority)
                )
            if state["count"] > len(shown):
                block.lines.append(_Line(f"    ... {state['count'] - len(shown)} more", priority))
        if section.get("unassigned"):
            block.lines.append(
                _Line(f"  without a project: {section['unassigned']}", PRIORITIES["open"])
            )
        blocks.append(block)

    note = data.get("housekeeping")
    if note:
        blocks.append(
            _Block(
                [""],
                [
                    _Line(
                        f"Housekeeping: {note['overflow_due']} finished entries in Now are older than "
                        f"{note['retention_days']} days. Ask the user, then call overflow (see overflow_due).",
                        PRIORITIES["attention"],
                    )
                ],
            )
        )
    projects = data.get("projects", [])
    if projects:
        block = _Block(["", "Projects"])
        for p in projects:
            mark = "*" if p["project"] == scope["project"] else " "
            git = p.get("git")
            repo = f" | {git['branch']}, {git['uncommitted']} uncommitted" if git else ""
            block.lines.append(
                _Line(
                    f" {mark}{p['project']}: {p['in_flight']} in flight, {p['open']} open{repo}",
                    PRIORITIES["projects"],
                )
            )
        blocks.append(block)
    library = data.get("library")
    if library:
        block = _Block(["", "Saved scripts (run_action)"])
        block.lines += [
            _Line(f"  {p['id']}: {_clip(p['title'])}", PRIORITIES["open"]) for p in library["shown"]
        ]
        if library["more"]:
            block.lines.append(
                _Line(f"  and {library['more']} more: list_actions", PRIORITIES["open"])
            )
        if library["waiting"]:
            block.lines.append(
                _Line(
                    f"  {library['waiting']} waiting for approval (a person runs keel actions approve <id>)",
                    PRIORITIES["open"],
                )
            )
        blocks.append(block)
    for section in data.get("actions", []):  # lines an approved session_start action added
        block = _Block(["", f"{section['title']} (action {section['action']})"])
        block.lines += [_Line(f"  {_clip(line)}", PRIORITIES["open"]) for line in section["lines"]]
        blocks.append(block)
    reference = data.get("reference")
    if reference:
        block = _Block(["", "Where things are (pinned)"])
        block.lines += [_Line(f"  {_clip(line)}", PRIORITIES["reference"]) for line in reference]
        block.lines.append(
            _Line(
                "  details and addresses: list_items or search on the links collection",
                PRIORITIES["reference"],
            )
        )
        blocks.append(block)
    waiting = data.get("waiting")
    if waiting:
        block = _Block(["", "Waiting on you"])
        for w in waiting:
            title = f" {_clip(w['title'])}" if w["title"] else ""
            block.lines.append(
                _Line(
                    f"  {w['collection']}/{w['id']}:{title} ({w['why']})", PRIORITIES["attention"]
                )
            )
        blocks.append(block)
    news = data.get("whats_new")
    if news:
        attention = PRIORITIES["attention"]
        block = _Block(["", f"Keel was updated ({news['from']} to {news['to']})"])
        block.lines += [_Line(f"  {_clip(note)}", attention) for note in news["notes"][:NEWS_SHOWN]]
        more = news["more"] + max(0, len(news["notes"]) - NEWS_SHOWN)
        if more:
            block.lines.append(_Line(f"  and {more} more: keel whats-new", attention))
        block.lines.append(
            _Line(
                "  tell the user in a sentence or two; setup_status lists anything that needs a decision",
                attention,
            )
        )
        blocks.append(block)
    setup = data.get("setup")
    if setup:
        blocks.append(
            _Block(
                ["", "Setup"],
                [
                    _Line(
                        f"  {setup['summary']} (mode {setup['mode']}); {setup['next']}",
                        PRIORITIES["attention"],
                    )
                ],
            )
        )
    pending = data.get("onboarding")
    if pending:
        block = _Block(["", "Onboarding pending"])
        attention = PRIORITIES["attention"]
        if pending["unregistered"]:
            names = ", ".join(
                f"{u['path']} ({u['stack']})" if u["stack"] else u["path"]
                for u in pending["unregistered"]
            )
            block.lines.append(_Line(f"  folders not registered as projects: {names}", attention))
        if pending["projects_without_docs"]:
            block.lines.append(
                _Line(
                    f"  projects without docs: {', '.join(pending['projects_without_docs'])}",
                    attention,
                )
            )
        for doc in pending["stale_docs"][:STALE_SHOWN]:
            block.lines.append(
                _Line(f"  stale doc: {doc['id']} ({doc['project']}): {doc['reason']}", attention)
            )
        hidden = pending.get("stale_total", len(pending["stale_docs"])) - min(
            len(pending["stale_docs"]), STALE_SHOWN
        )
        if hidden > 0:  # the rest are one line, not a list every session
            block.lines.append(
                _Line(
                    f"  and {hidden} more stale docs: keel docs lists them (--prompt gives the instruction to refresh them)",
                    attention,
                )
            )
        blocks.append(block)
    health = data["health"]
    if health["errors"] or health["warnings"]:
        blocks.append(
            _Block(
                [""],
                [
                    _Line(
                        f"Health: {health['errors']} errors, {health['warnings']} warnings (keel doctor)",
                        PRIORITIES["attention"],
                    )
                ],
            )
        )
    if (memory := data.get("memory")) and (found := smriti.lines(memory)):
        blocks.append(_Block([""], [_Line(t, PRIORITIES["memory"]) for t in found]))
    return blocks


def _flatten(blocks: list[_Block], cut: int) -> list[str]:
    """The lines of priority `cut` or better, each heading only when something under it is shown."""
    out: list[str] = []
    for block in blocks:
        kept = [line.text for line in block.lines if line.priority <= cut]
        if kept:
            out += [*block.heading, *kept]
    return out


def render(data: dict[str, Any], *, budget: int | None = None) -> list[str]:
    """The briefing text. With `budget` (in tokens, estimated), lower-priority classes are left out until it fits,
    and a last line says how many lines were left out."""
    blocks = _blocks(data)
    everything = _flatten(blocks, max(PRIORITIES.values()))
    if budget is None:
        return everything
    floor = PRIORITIES["in-flight"]  # the header and in-flight work are never left out
    for cut in sorted(set(PRIORITIES.values()), reverse=True):
        if cut < floor:
            break
        shown = _flatten(blocks, cut)
        if estimate_tokens("\n".join(shown)) <= budget or cut == floor:
            if len(shown) < len(everything):
                shown.append(
                    f"({len(everything) - len(shown)} lines left out to fit the budget of {budget} tokens: "
                    "run `keel briefing` for everything)"
                )
            return shown
    return everything


HOOK_BUDGET = 1200  # tokens (estimated) the session-start briefing may take; the hook's default

HOOK_FOOTER = (
    "This project keeps its work in Keel (.keel/: plain JSON and Markdown you can read). Finished work is "
    "recorded for you when you stop, so you need not remember; add_item, move_item and finish_item make it exact. "
    "Write through the keel MCP tools (briefing, search, list_items, add_item, move_item, doctor) or, if they are "
    "not available (Claude Code may still be waiting for the user to approve the server: tell them to run /mcp), "
    "the CLI: `keel list <collection> --state S`, `keel show <collection> <id>`, `keel add`, `keel move`, "
    "`keel doctor` (add --json for a script). New here? `keel agent-guide` is a one-page guide."
)

ONBOARDING_FOOTER = (
    " Onboarding is pending (see above): offer to run it, using the keel-onboard skill or the Onboarding "
    "section of `keel agent-guide`, and wait for the user's go-ahead before writing anything."
)


def session_start_text(
    data: dict[str, Any], budget: int = HOOK_BUDGET, changes: Sequence[str] = ()
) -> str:
    """Exactly what the session-start hook puts in front of an agent: what changed, the budgeted briefing, and the
    pointer text. One definition, so the hook and the context-cost line in the doctor cannot disagree."""
    footer = HOOK_FOOTER + (ONBOARDING_FOOTER if data.get("onboarding") else "")
    lead = [*changes, ""] if changes else []
    return "\n".join([*lead, *render(data, budget=budget)]) + "\n\n" + footer
