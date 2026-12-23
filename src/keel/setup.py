"""The setup checklist: what is left to do to have Keel fully working in a project, as data.

One list, read by every surface (the `setup_status` tool, `keel setup`, the briefing's one-line summary), so they
cannot disagree. Each step is `done`, `pending` (do it; the step says how) or `decide` (it needs a choice the
person owns). The workspace's `agent_setup` mode says how an agent treats a `decide` step: `ask` the person first
(the default), or `auto`: apply the step's default and report what was done.

Steps that write files outside `.keel/` (the agent files, the session hook, `.mcp.json`) carry a command for the
person or for the agent's own shell; tools never write those. A step is a function, so a new feature adds its
setup question by adding one to `STEPS`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from keel import modes, permissions, private, setup_guided
from keel.agents import plan_agent_files
from keel.assets import asset_statuses
from keel.briefing import onboarding
from keel.discover import discover
from keel.doctor import diagnose
from keel.errors import ConflictError, KeelError
from keel.projects import folder_projects, project_dir, project_paths
from keel.store import Workspace
from keel.wiring import server_approval


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    state: str  # done, pending, decide
    detail: str
    question: str | None = None
    options: list[str] = field(default_factory=list)
    default: str | None = None
    action: dict[str, Any] | None = None  # {"tool": ..., "arguments": ...} or {"command": ...}

    def to_document(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "state": self.state,
            "detail": self.detail,
        }
        if self.question:
            document["question"] = self.question
        if self.options:
            document["options"] = self.options
        if self.default:
            document["default"] = self.default
        if self.action:
            document["action"] = self.action
        return document


StepFn = Callable[[Workspace], Step]


def _workspace(ws: Workspace) -> Step:
    return Step(
        "workspace", "Workspace", "done", f"“{ws.config['name']}” exists at {ws.root.name}/."
    )


def _projects(ws: Workspace) -> Step:
    title = "Projects to track"
    automatic = set(folder_projects(ws))
    untracked = [c for c in discover(ws) if not c.registered and c.id not in automatic]
    tracked = len(project_paths(ws))
    if not untracked:
        what = f"{tracked} tracked" if tracked else "no project folders found yet"
        return Step("projects", title, "done", what + ".")
    names = ", ".join(c.id for c in untracked)
    return Step(
        "projects",
        title,
        "decide",
        f"Found {len(untracked)} folder(s) that are not tracked: {names} ({tracked} tracked).",
        question=f"Track these folders as projects ({names})? Say which, or none.",
        options=["all", "choose some", "none (do not suggest them again)"],
        default="all",
        action={
            "tool": "apply_setup",
            "arguments": {"step": "projects", "ids": [c.id for c in untracked]},
        },
    )


def _home(ws: Workspace) -> Step:
    title = "Where the workspace lives"
    try:
        here = private.layout(ws)
    except KeelError:
        return Step("home", title, "done", "Nothing to decide here.")
    if not here.applies:
        return Step(
            "home",
            title,
            "done",
            "Not a .keel folder inside a git repository, so there is nothing to decide.",
        )
    if here.own_repo and here.hidden:
        remote = f" (remote: {here.remote})" if here.remote else " (no remote yet)"
        return Step(
            "home", title, "done", f"In a repository of its own, which the project ignores{remote}."
        )
    if here.choice == private.PROJECT and not here.own_repo:
        return Step("home", title, "done", "Kept in the project's repository, as you chose.")
    if here.own_repo or here.choice == private.SEPARATE:
        return Step(
            "home",
            title,
            "pending",
            "You chose to keep .keel/ out of the project's repository, but the project does not ignore it yet.",
            action={"command": "keel private"},
        )
    return Step(
        "home",
        title,
        "decide",
        ".keel/ holds your todos, notes and docs and is part of this project's git repository. A private repository "
        "can keep it; a public one would publish it.",
        question="Keep .keel/ in this project's repository (fine for a private one), or out of it, in a repository of "
        "its own that the project ignores (right for a public one)? Either is fine; it is your choice.",
        options=["keep it in this repository", "keep it out (its own repository)"],
        default=None,
        action={"command": "keel private"},
    )


def _agent_done(project: Any, what: str) -> bool:
    try:
        return not any(p.changed for p in plan_agent_files(project, what))
    except ConflictError:  # a file Keel cannot read: not done; applying says why
        return False


def _agent_files(ws: Workspace) -> Step:
    title = "Agent instructions (skills and AGENTS.md)"
    project = project_dir(ws)
    states = {s.state for s in asset_statuses(project)}
    if states == {"missing"}:
        return Step(
            "agent-files",
            title,
            "pending",
            "The skills and the AGENTS.md block are not installed, so an agent does not know how to use Keel here.",
            action={"command": "keel init-agent --write all"},
        )
    if "stale" in states:
        return Step(
            "agent-files",
            title,
            "pending",
            "Some are from an older Keel; refreshing keeps anything you edited.",
            action={"command": "keel update-agent"},
        )
    return Step("agent-files", title, "done", "Installed and current.")


def _wiring(step_id: str, title: str, what: str, why: str) -> StepFn:
    def step(ws: Workspace) -> Step:
        if _agent_done(project_dir(ws), what):
            return Step(step_id, title, "done", "In place.")
        return Step(
            step_id,
            title,
            "pending",
            why,
            action={"command": f"keel init-agent --write {what}"},
        )

    return step


_register_mcp = _wiring(
    "mcp",
    "MCP server registration",
    "mcp",
    "The agent cannot call Keel's tools until the server is registered in .mcp.json.",
)


def _mcp(ws: Workspace) -> Step:
    """Registered is not enough: Claude Code uses a project's server only once a person has approved it. There is
    no action, since no command can approve it."""
    step = _register_mcp(ws)
    if step.state != "done":
        return step
    approval = server_approval(project_dir(ws))
    if approval is None:
        return step
    if approval == "approved":
        return Step(step.id, step.title, "done", "In place, and approved in Claude Code.")
    if approval == "rejected":
        detail = (
            "In .mcp.json, but Claude Code was told not to use it, so the agent has no Keel tools. Run: claude mcp "
            "reset-project-choices, then start `claude` in this folder and approve 'keel'."
        )
    else:
        detail = (
            "In .mcp.json, but not approved in Claude Code as far as Keel can see, so the agent may have no Keel "
            "tools. Start `claude` in this folder and approve 'keel' when asked, or run /mcp."
        )
    return Step(step.id, step.title, "pending", detail)


def _modes(ws: Workspace) -> Step:
    title = "Your modes"
    if (modes.modes_dir(ws.root) / modes.NONE_MARKER).is_file():
        return Step("modes", title, "done", "You chose not to generate mode commands.")
    project = project_dir(ws)
    outputs = modes.plan_outputs(project, ws.root)
    if not any(o.state == "missing" for o in outputs):
        return Step("modes", title, "done", "Mode commands and the AGENTS.md section are in place.")
    return Step(
        "modes",
        title,
        "decide",
        "Modes (plan, review, audit, dev ...) are ready but not yet generated as commands for your agents.",
        question="Generate the Claude Code commands and an AGENTS.md section for your modes, or none?",
        options=["generate", "none (do not ask again)"],
        default="generate",
        action={"command": "keel modes sync --write"},
    )


def _docs(ws: Workspace) -> Step:
    title = "Project docs"
    pending = onboarding(ws, None, project_paths(ws))
    missing, stale = pending.get("projects_without_docs", []), pending.get("stale_docs", [])
    if not (missing or stale):
        return Step("docs", title, "done", "Every tracked project has docs, and none is stale.")
    parts = []
    if missing:
        parts.append(f"no docs yet: {', '.join(missing)}")
    if stale:
        parts.append(f"stale: {', '.join(d['id'] for d in stale[:5])}")
    return Step(
        "docs",
        title,
        "pending",
        "; ".join(parts)
        + ". Follow the keel-onboard skill (read the project, write the Markdown, mark it verified).",
    )


def _health(ws: Workspace) -> Step:
    report = diagnose(ws.root)
    if report.errors:
        return Step(
            "health",
            "Health check",
            "pending",
            f"The doctor found {report.errors} error(s); run `doctor` and fix them first.",
            action={"tool": "doctor", "arguments": {}},
        )
    return Step("health", "Health check", "done", f"No errors ({report.warnings} warning(s)).")


def _permissions(ws: Workspace) -> Step:
    title = "Permissions"
    if permissions.declined(ws):
        return Step(
            "permissions", title, "done", "You chose not to be asked about permission rules."
        )
    todo = permissions.missing(ws)
    if not todo:
        return Step("permissions", title, "done", "Every rule Keel's features need is allowed.")
    names = ", ".join(s.id for s in todo)
    return Step(
        "permissions",
        title,
        "decide",
        f"Claude Code will stop to ask about these the first time they are needed: {names}.",
        question="Allow these exact rules in this project's local settings (not committed)? See them with: keel permissions",
        options=["allow", "no thanks (do not ask again)"],
        default=None,
        action={"command": "keel setup --guided"},
    )


def _telegram(ws: Workspace) -> Step:
    title = "Telegram (optional)"
    if setup_guided.telegram_on():
        return Step("telegram", title, "done", "Set up for this machine: every project can use it.")
    if setup_guided.telegram_declined():
        return Step("telegram", title, "done", "You chose not to be asked about Telegram.")
    return Step(
        "telegram",
        title,
        "decide",
        "Telegram pings your phone when Claude finishes and takes your reply into the session; set up once for every project.",
        question="Set up Telegram on this machine? It needs your bot's token typed by you, at a terminal.",
        options=["set it up", "no thanks (do not ask again)"],
        default=None,
        action={"command": "keel setup --guided"},
    )


STEPS: list[StepFn] = [
    _workspace,
    _projects,
    _home,
    _agent_files,
    _wiring(
        "hook",
        "Session-start hook",
        "hooks",
        "Without it an agent must remember to look; with it every session begins with the briefing.",
    ),
    _mcp,
    _modes,
    _docs,
    _telegram,
    _permissions,
    _health,
]
ESSENTIAL_SETUP = frozenset(
    {"workspace", "agent-files", "hook", "mcp", "health"}
)  # without these Keel does not work
SLOW: list[StepFn] = [_health]  # the doctor reads the whole workspace


def setup_steps(ws: Workspace, *, cheap: bool = False) -> list[Step]:
    """The checklist. `cheap` leaves out the doctor, for the briefing that runs at every session start. It is not
    run and then dropped: it is not run."""
    return [fn(ws) for fn in STEPS if not (cheap and fn in SLOW)]


MODE_TEXT = {
    "ask": "Mode ask: for a `decide` step, put its question to the user in plain words and apply only what they "
    "choose. For a `pending` step with a command, tell the user what it does and run it only if they agree.",
    "auto": "Mode auto: the user asked you to set things up. Apply each `decide` step's default (its action), run "
    "each `pending` command that only writes Keel's own files, then tell the user briefly what you did. Never "
    "move or delete their folders, never write secrets, and still show a preview before sending anything.",
}


def setup_status(ws: Workspace, *, cheap: bool = False) -> dict[str, Any]:
    steps = setup_steps(ws, cheap=cheap)
    open_ids = [s.id for s in steps if s.state != "done"]
    return {
        "mode": ws.agent_setup,
        "summary": (
            f"{len(open_ids)} of {len(steps)} setup steps need attention: {', '.join(open_ids)}"
            if open_ids
            else "setup is complete"
        ),
        "instructions": MODE_TEXT[ws.agent_setup],
        "steps": [s.to_document() for s in steps],
    }
