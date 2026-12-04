"""Instructions for AI agents, generated from the tool specifications so they cannot drift from the tools.

Two forms of the same text: a block for an `AGENTS.md` file (read by Codex and other agents) and a Claude Code
skill file. The block sits between markers, so running the command again updates it and never touches the rest
of the file. Nothing here reads a workspace's items, so nothing private can end up in the text.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keel.errors import ConflictError
from keel.stamp import stamp
from keel.toolspec import load_specs
from keel.wiring import HOOK_COMMAND, MCP_FILE

BEGIN = "<!-- keel:begin -->"
END = "<!-- keel:end -->"

SKILL_DESCRIPTION = (
    "Use when the user asks about this project's todos, sprints, RCAs, releases, changelog, docs, links, "
    "test accounts, projects or notes, or wants to add, find, update or move any of them. Works on the "
    "project's Keel workspace through the keel MCP tools."
)


def _tool_lines() -> str:
    lines = []
    for spec in load_specs().values():
        first = spec.description.split(". ")[0].rstrip(".")
        if (
            len(first) > 110
        ):  # a long first sentence is a list after a colon: keep what comes before it
            first = first.split(":")[0]
        lines.append(f"- `{spec.name}` ({spec.tier}): {first}.")
    return "\n".join(lines)


def _body() -> str:
    return f"""## Project workspace (Keel)

This project keeps its todos, RCAs, releases, docs, links, accounts, projects and notes in a Keel workspace
(the hidden `.keel/` folder), reached through the `keel` MCP server. Use it instead of editing those records
by hand, and do not edit the JSON files under `.keel/` directly: the tools validate every change. (Markdown
documents under `.keel/docs/` are plain text and may be written directly.) New to this workspace? Call the
`get_schema` tool (or run `keel agent-guide` in a terminal) first: it lists the collections, their fields and states,
and how to add and move things.

How to work:

0. If the briefing has a `setup` line, call `setup_status`: it lists what is left (which folders to track, agent
   files, the session hook, the MCP registration, project docs) and its `mode` says how to treat a decision.
   In `ask` mode put each question to the user in plain words and apply only what they choose; in `auto` mode
   the user asked you to set things up, so apply the defaults and tell them briefly what you did. Never change
   a setup mode to `auto` yourself unless the user asked for it.
1. Call `briefing` first: what is in flight, open and done, and each project's state. When the user names a
   project ("work on android"), pass `project` to `briefing`, `list_items` and `search` to stay inside it.
   Call `get_context` to learn what the workspace holds.
2. Look before you add: `search`, then `list_items` or `get_item`. If a task mentions a store, a doc or a tool, check
   the pinned quick links first (the briefing names them; `list_items` on `links` has the descriptions and addresses).
3. Change a state only with `move_item`. If a move is refused, the message says which rule failed; satisfy
   it, do not work around it.
4. Give every item a short title and a description a teammate can read cold.
5. Run `doctor` after a bulk change.
6. If the briefing has a `housekeeping` note, finished work in `now` is older than the retention period: show the
   user `overflow_due`, and call `overflow` only after they agree. Change the period with `set_retention` only
   when asked.

Rules:

- Secrets are references such as `env:NAME`. Never ask for, print or write a secret value; secret fields show
  as masked.
- There is no delete tool. To retire an item, move it to a final state; deleting is a person's action
  (`keel delete`).
- If write tools are missing, the server runs read-only. Say so instead of editing files another way.
- Send a message (`send_message`) only when the user asks. The first call returns a preview: show it to the
  user, and only if they agree call again with identical arguments. Never put a secret in a message.
- To report a problem or an idea about Keel itself, call `draft_feedback` (describe it in general terms, never with
  project data), show the user the draft, and give them the command it returns. Never file it for them: the
  command looks for similar issues and sends only with `--submit`.
- To send a report, make it with `render_report` (Markdown in, PDF out) and pass its name as `attachment`;
  only reports made that way can be attached.

Tools:

{_tool_lines()}

Without MCP, the same from a terminal: `keel context`, `keel search <words>`, `keel list <collection>`,
`keel show <collection> <id>`, `keel add`, `keel move`, `keel doctor`.
"""


def _onboarding_body() -> str:
    return """## Onboarding and refresh (Keel)

When `briefing` has an `onboarding` section (folders not registered as projects, projects without docs, stale
docs), offer to handle it and wait for the user's go-ahead. Never change a project's source files; write only
the Markdown documents below and, through the tools, the workspace.

1. Track projects: call `setup_status`. For the folders it lists, ask the user which to track (in `auto` mode,
   track all of them), then call `apply_setup` with step `projects`: `ids` for the ones to track and `ignore`
   for folder names that are not projects (they are not suggested again). Never move or rename their folders.
2. For each project without docs, read its README, build files, top-level folders and any `CLAUDE.md` or
   `AGENTS.md`, then write these Markdown files under `.keel/docs/<project>/`:
   `structure.md` (what lives where), `architecture.md` (modules or layers, how data and control flow, the key
   decisions and why), `conventions.md` (naming, patterns, rules to follow), `commands.md` (how to build, test,
   run, lint and release). Be factual: write "not found" rather than guess.
3. Register each file with `add_item` into `docs`: `project`, `kind` (structure, architecture, conventions or
   commands), a one-line description, `path` `.keel/docs/<project>/<kind>.md`, and `watches`: the paths,
   relative to the project folder, whose change would make the doc stale (build files, the main source
   folder). Then call `mark_verified` on it.
4. Also write `.keel/docs/hub/structure.md` for the folder above the projects: what each project folder is and
   how they relate, and register it the same way (without `watches`).
5. Refresh: for each stale doc, read what changed in its watched paths since its verified commit (`git log` and
   `git diff --stat` in the project folder), update the Markdown file, then call `mark_verified`.
6. Finish with `doctor`.
"""


def agents_md_block() -> str:
    """The block to place in an AGENTS.md file, markers included, stamped inside the markers."""
    inner = (
        "<!-- generated by `keel init-agent`; edit outside these markers -->\n"
        f"{_body()}\n{_onboarding_body()}"
    )
    return f"{BEGIN}\n{stamp(inner)}{END}\n"


def skill_text() -> str:
    """A Claude Code skill file (`.claude/skills/keel/SKILL.md`)."""
    return stamp(f"---\nname: keel\ndescription: {SKILL_DESCRIPTION}\n---\n\n{_body()}")


ONBOARD_DESCRIPTION = (
    "Use when the user asks to onboard, set up or refresh Keel for this folder, or when the briefing reports "
    "onboarding pending: folders not registered as projects, projects without docs, or stale docs. Registers "
    "the projects, writes their structure, architecture, conventions and command docs, and keeps them current."
)


def onboard_skill_text() -> str:
    """A Claude Code skill for onboarding and refreshing (`.claude/skills/keel-onboard/SKILL.md`)."""
    return stamp(
        f"---\nname: keel-onboard\ndescription: {ONBOARD_DESCRIPTION}\n---\n\n{_onboarding_body()}"
    )


def apply_block(existing: str, block: str) -> str:
    """`existing` with the Keel block created, appended or replaced in place. Raises ValueError if the markers are broken."""
    start = existing.find(BEGIN)
    end = existing.find(END)
    if start == -1 and end == -1:
        if not existing.strip():
            return block
        return existing.rstrip("\n") + "\n\n" + block
    if start == -1 or end == -1 or end < start:
        raise ValueError(
            f"the Keel block markers are incomplete; fix {BEGIN} and {END} by hand first"
        )
    return existing[:start] + block.rstrip("\n") + existing[end + len(END) :]


def apply_session_hook(existing: str) -> str:
    """The text of a Claude Code settings file with the Keel session-start hook added once.

    Everything else in the file is kept. Raises ValueError if the file is not a JSON object or its hooks are not
    shaped as Claude Code expects, so a file we do not understand is never overwritten.
    """
    try:
        settings: Any = json.loads(existing) if existing.strip() else {}
    except json.JSONDecodeError as error:
        raise ValueError("settings.json is not valid JSON; fix it by hand first") from error
    if not isinstance(settings, dict):
        raise ValueError("settings.json is not a JSON object; fix it by hand first")
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(
            "settings.json has a hooks entry that is not an object; fix it by hand first"
        )
    groups = hooks.setdefault("SessionStart", [])
    if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
        raise ValueError("settings.json has a SessionStart entry that is not a list of groups")
    present = any(
        isinstance(h, dict) and h.get("command") == HOOK_COMMAND
        for group in groups
        for h in group.get("hooks", [])
    )
    if not present:
        groups.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": HOOK_COMMAND,
                        "timeout": 15,
                        "statusMessage": "Loading Keel briefing...",
                    }
                ]
            }
        )
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


MCP_SERVER = {
    "command": "keel",
    "args": ["mcp"],
}  # no paths: keel finds the workspace from the folder it runs in


def apply_mcp_server(existing: str) -> str:
    """The text of a project `.mcp.json` with the Keel MCP server registered once.

    Other servers, and a `keel` entry a person already wrote, are kept as they are. Raises ValueError if the file
    is not shaped as Claude Code expects, so a file we do not understand is never overwritten.
    """
    try:
        config: Any = json.loads(existing) if existing.strip() else {}
    except json.JSONDecodeError as error:
        raise ValueError(".mcp.json is not valid JSON; fix it by hand first") from error
    if not isinstance(config, dict):
        raise ValueError(".mcp.json is not a JSON object; fix it by hand first")
    servers = config.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(
            ".mcp.json has an mcpServers entry that is not an object; fix it by hand first"
        )
    servers.setdefault("keel", dict(MCP_SERVER))
    return json.dumps(config, indent=2, ensure_ascii=False) + "\n"


@dataclass(frozen=True)
class FilePlan:
    """One file the agent setup would create or change: what it holds now and what it would hold."""

    label: str
    path: Path
    current: str | None
    proposed: str
    kind: str = "config"  # skill and block are stamped text Keel generates; config is a settings file it merges into

    @property
    def changed(self) -> bool:
        return self.current != self.proposed

    def diff(self) -> str:
        return "".join(
            difflib.unified_diff(
                (self.current or "").splitlines(keepends=True),
                self.proposed.splitlines(keepends=True),
                fromfile=f"{self.path.name} (now)",
                tofile=f"{self.path.name} (after)",
            )
        )


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def plan_agent_files(project: Path, what: str) -> list[FilePlan]:
    """What `init-agent --write <what>` would do in `project`, without doing it. `what` is skill, agents-md,
    hooks, mcp or all (skill and agents-md only: files that change what an agent may run, settings.json and
    .mcp.json, are never part of `all`)."""
    plans: list[FilePlan] = []
    if what in {"skill", "all"}:
        for label, folder, text in (
            ("Claude skill: how to use Keel", "keel", skill_text()),
            ("Claude skill: onboarding", "keel-onboard", onboard_skill_text()),
        ):
            path = project / ".claude" / "skills" / folder / "SKILL.md"
            plans.append(FilePlan(label, path, _read(path), text, "skill"))
    if what in {"agents-md", "all"}:
        path = project / "AGENTS.md"
        current = _read(path)
        try:
            proposed = apply_block(current or "", agents_md_block())
        except ValueError as error:
            raise ConflictError(str(error)) from error
        plans.append(
            FilePlan("AGENTS.md block (Codex and others)", path, current, proposed, "block")
        )
    if what == "hooks":
        path = project / ".claude" / "settings.json"
        current = _read(path)
        try:
            proposed = apply_session_hook(current or "")
        except ValueError as error:
            raise ConflictError(str(error)) from error
        plans.append(FilePlan("Session-start hook (Claude Code)", path, current, proposed))
    if what == "mcp":
        path = project / MCP_FILE
        current = _read(path)
        try:
            proposed = apply_mcp_server(current or "")
        except ValueError as error:
            raise ConflictError(str(error)) from error
        plans.append(FilePlan("MCP server registration (Claude Code)", path, current, proposed))
    return plans


def write_plans(plans: list[FilePlan]) -> list[Path]:
    """Write every plan that changes something. Returns the paths written."""
    written: list[Path] = []
    for plan in plans:
        if plan.changed:
            plan.path.parent.mkdir(parents=True, exist_ok=True)
            plan.path.write_text(plan.proposed, encoding="utf-8")
            written.append(plan.path)
    return written
