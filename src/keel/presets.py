"""Presets: starter collections and workflows a team can install, edit or ignore. They are data, not code."""

from __future__ import annotations

from dataclasses import replace

from keel.errors import NotFoundError
from keel.model import Collection, FieldDef
from keel.store import Workspace
from keel.work import WORK_FIELDS
from keel.workflow import ANY, Move, Rule, State, Workflow


def _verified_rule(require_verification: bool) -> tuple[Rule, ...]:
    return (Rule("require_verified"),) if require_verification else ()


_DROP_RULES = (
    Rule("require_field", "drop_reason", message="say why it is dropped (field drop_reason)"),
)


def _todo_workflow(definition_of_done: bool, require_verification: bool = False) -> Workflow:
    to_testing_rules = (
        (
            Rule(
                "require_related",
                "todo",
                "changelog",
                "add a changelog entry for this todo first",
            ),
        )
        if definition_of_done
        else ()
    ) + _verified_rule(require_verification)
    return Workflow(
        id="todo",
        title="Todo",
        description="open, in progress, testing, done, or dropped (no longer wanted, with a reason). "
        "Done and dropped items can be reopened.",
        states=(
            State("open", "Open", initial=True),
            State("in-progress", "In progress"),
            State("testing", "Testing"),
            State("done", "Done", final=True),
            State("dropped", "Dropped", final=True),
        ),
        moves=(
            Move("open", "in-progress"),
            Move("in-progress", "testing", to_testing_rules),
            Move("testing", "done"),
            Move("testing", "in-progress"),
            Move("done", "open"),
            Move("open", "dropped", _DROP_RULES),
            Move("in-progress", "dropped", _DROP_RULES),
            Move("testing", "dropped", _DROP_RULES),
            Move("dropped", "open"),
        ),
    )


RCA_WORKFLOW = Workflow(
    id="rca",
    title="Root cause analysis",
    description="open, analysing, fixed, closed. A closed analysis can be reopened.",
    states=(
        State("open", "Open", initial=True),
        State("analysing", "Analysing"),
        State("fixed", "Fixed"),
        State("closed", "Closed", final=True),
    ),
    moves=(
        Move("open", "analysing"),
        Move("analysing", "fixed"),
        Move("fixed", "closed"),
        Move("closed", "open"),
    ),
)

RELEASE_WORKFLOW = Workflow(
    id="release",
    title="Release",
    description="planned, testing, live. Anything can be put back to planned.",
    states=(
        State("planned", "Planned", initial=True),
        State("testing", "Testing"),
        State("live", "Live", final=True),
    ),
    moves=(
        Move("planned", "testing"),
        Move("testing", "live"),
        Move(ANY, "planned"),
    ),
)


def ensure_dropped(workspace: Workspace) -> bool:
    """Give a todo workflow made before `dropped` existed that final state, with the moves into it from the states it
    has. Only adds: nothing is changed or removed. Returns whether it changed anything. `keel upgrade` calls it."""
    try:
        flow = workspace.get_workflow("todo")
    except NotFoundError:
        return False
    if any(s.id == "dropped" for s in flow.states):
        return False
    have = {s.id for s in flow.states}
    wanted = (
        Move("open", "dropped", _DROP_RULES),
        Move("in-progress", "dropped", _DROP_RULES),
        Move("testing", "dropped", _DROP_RULES),
        Move("dropped", "open"),
    )
    moves = tuple(m for m in wanted if {m.from_state} <= have | {"dropped"})
    workspace.replace_workflow(
        replace(
            flow,
            states=(*flow.states, State("dropped", "Dropped", final=True)),
            moves=(*flow.moves, *moves),
        )
    )
    workspace.add_missing_fields("todos", (FieldDef("drop_reason", "text", "Why it was dropped"),))
    return True


def install_tracker(
    workspace: Workspace, *, definition_of_done: bool = False, require_verification: bool = False
) -> None:
    """Todos, RCAs, releases and a changelog, each with a workflow, plus projects and docs.

    With `definition_of_done`, moving a todo to testing needs a changelog entry whose `todo` field names it.
    With `require_verification`, it also needs a passing verification at the current commit.
    Running it again is safe: existing workflows and collections are kept, and a collection only gains the
    preset's fields it does not have yet (nothing is changed or removed).
    """
    _install(
        workspace,
        (_todo_workflow(definition_of_done, require_verification), RCA_WORKFLOW, RELEASE_WORKFLOW),
        _tracker_collections(),
    )


def _install(
    workspace: Workspace, workflows: tuple[Workflow, ...], collections: tuple[Collection, ...]
) -> None:
    existing_workflows = {w.id for w in workspace.list_workflows()}
    for workflow in workflows:
        if workflow.id not in existing_workflows:
            workspace.create_workflow(workflow)
    existing_collections = {c.id for c in workspace.list_collections()}
    for collection in collections:
        if collection.id not in existing_collections:
            workspace.create_collection(collection)
        else:
            workspace.add_missing_fields(collection.id, collection.fields)


def _tracker_collections() -> tuple[Collection, ...]:
    collections: tuple[Collection, ...] = (
        Collection(
            "todos",
            "Todos",
            "Work to do, with a priority, the project it belongs to and its sprint.",
            workflow="todo",
            fields=(
                FieldDef("priority", "text", "Priority"),
                FieldDef("project", "text", "Project"),
                FieldDef("sprint", "text", "Sprint"),
                FieldDef("source", "text", "Source"),
                FieldDef("drop_reason", "text", "Why it was dropped"),
                *WORK_FIELDS,
            ),
        ),
        Collection(
            "rcas",
            "Root cause analyses",
            "One entry per incident: what happened, why, and the fix.",
            workflow="rca",
            fields=(FieldDef("severity", "text", "Severity"), FieldDef("project", "text")),
        ),
        Collection(
            "releases",
            "Releases",
            "Versions that are planned, in test or live.",
            workflow="release",
            fields=(FieldDef("version", "text", "Version", True), FieldDef("project", "text")),
        ),
        Collection(
            "changelog",
            "Changelog",
            "What changed. The todo field names the todo the change belongs to.",
            fields=(
                FieldDef("todo", "text", "Todo"),
                FieldDef("project", "text", "Project"),
                FieldDef("version", "text", "Version"),
                FieldDef("status", "text", "Status"),
            ),
        ),
    )
    collections += (
        Collection(
            "projects",
            "Projects",
            "The projects of this workspace: where they live, how they deploy.",
            view="cards",
            fields=(
                FieldDef("short", "text", "Short name"),
                FieldDef("repository", "url", "Repository"),
                FieldDef("branch", "text", "Branch"),
                FieldDef("stack", "text", "Stack"),
                FieldDef("deploy_workflow", "path", "Deploy workflow"),
            ),
        ),
        Collection(
            "docs",
            "Docs",
            "Notes, memos and documents. Each item points at a file; the text stays in the file. "
            "A doc that lists watched paths and a verified commit is flagged when git moves past it.",
            view="links",
            fields=(
                FieldDef("project", "text", "Project"),
                FieldDef("kind", "text", "Kind"),
                FieldDef("watches", "tags", "Watched paths"),
                FieldDef("verified_commit", "text", "Verified at commit"),
            ),
        ),
    )
    return collections


WORK_STATES = (
    State("planning", "Planning", initial=True),
    State("ready-for-implementation", "Ready for implementation"),
    State("implementation", "Implementation"),
    State("testing", "Testing"),
    State("on-hold", "On hold"),
    State("ready", "Ready"),
    State("completed", "Completed", final=True),
    State("archived", "Archived", final=True),
)
_OPEN = ("planning", "ready-for-implementation", "implementation", "testing", "ready")


def _work_workflow(definition_of_done: bool, require_verification: bool = False) -> Workflow:
    to_testing_rules = (
        (
            Rule(
                "require_related",
                "entry",
                "changelog",
                "add a changelog row for this entry first",
            ),
        )
        if definition_of_done
        else ()
    ) + _verified_rule(require_verification)
    moves = [
        Move("planning", "ready-for-implementation"),
        Move("ready-for-implementation", "implementation"),
        Move("ready-for-implementation", "planning"),
        Move("implementation", "testing", to_testing_rules),
        Move("testing", "implementation"),
        Move("testing", "ready"),
        Move("ready", "testing"),
        Move("ready", "completed"),
        Move("completed", "implementation"),  # reopened
        Move("archived", "planning"),
        Move("on-hold", "planning"),
        Move("on-hold", "ready-for-implementation"),
        Move("on-hold", "implementation"),
    ]
    moves += [Move(stage, "on-hold") for stage in _OPEN]
    moves += [Move(stage, "archived") for stage in (*_OPEN, "on-hold")]
    return Workflow(
        id="work",
        title="Work",
        description="planning, ready for implementation, implementation, testing, on hold, ready, "
        "completed (or archived). Finished work overflows into the changelog.",
        states=WORK_STATES,
        moves=tuple(moves),
    )


def _changelog_workflow() -> Workflow:
    flow = ("dev", "testing", "mr", "qa", "ready")
    moves = [Move(a, b) for a in flow for b in flow if a != b]
    moves += [Move(stage, "live") for stage in flow]
    moves += [Move(stage, "archived") for stage in flow]
    moves += [Move("live", "testing"), Move("archived", "dev")]
    return Workflow(
        id="changelog",
        title="Changelog status",
        description="dev, testing, mr, qa, ready, live. Archived marks work that was dropped.",
        states=(
            State("dev", "Dev", initial=True),
            State("testing", "Testing"),
            State("mr", "MR"),
            State("qa", "QA"),
            State("ready", "Ready"),
            State("live", "Live", final=True),
            State("archived", "Archived", final=True),
        ),
        moves=tuple(moves),
    )


def _command_center_collections() -> tuple[Collection, ...]:
    base = {c.id: c for c in _tracker_collections()}
    todos = replace(
        base["todos"],
        title="Backlog",
        description="The backlog: work to do, with a priority, the project it belongs to and its release. "
        "An item is pulled into Now when work starts.",
        fields=base["todos"].fields + (FieldDef("release", "text", "Release"),),
    )
    now = Collection(
        "now",
        "Now",
        "Work in flight, by stage. Finished work (Completed or Archived) overflows into the changelog "
        "after the retention period.",
        workflow="work",
        fields=(
            FieldDef("project", "text", "Project"),
            FieldDef("kind", "text", "Kind"),
            FieldDef("priority", "text", "Priority"),
            FieldDef("todo", "text", "Backlog item"),
            FieldDef("release", "text", "Release"),
            FieldDef("carried", "number", "Days carried"),
            FieldDef("plan", "path", "Plan or analysis"),
            *WORK_FIELDS,
        ),
    )
    changelog = Collection(
        "changelog",
        "Changelog",
        "What changed: one row per change, with its date, type, release and status.",
        workflow="changelog",
        fields=(
            FieldDef("date", "date", "Date"),
            FieldDef("type", "text", "Type"),
            FieldDef("project", "text", "Project"),
            FieldDef("version", "text", "Version"),
            FieldDef("entry", "text", "Now entry"),
            FieldDef("todo", "text", "Backlog item"),
            FieldDef("plan", "path", "Plan or analysis"),
            FieldDef("priority", "text", "Priority"),
        ),
    )
    ordered = ("todos", "rcas", "releases", "projects", "docs")
    return (now, todos, changelog, *(base[i] for i in ordered if i not in {"todos"}))


def install_command_center(
    workspace: Workspace, *, definition_of_done: bool = False, require_verification: bool = False
) -> None:
    """Backlog, Now (work by stage), a changelog with statuses, RCAs, releases, projects and docs.

    With `definition_of_done`, work cannot move to testing before a changelog row names it in `entry`.
    Safe to run again, like the tracker preset. Use it on a new workspace: an existing changelog without a
    workflow is kept as it is.
    """
    _install(
        workspace,
        (
            _work_workflow(definition_of_done, require_verification),
            _changelog_workflow(),
            _todo_workflow(False),
            RCA_WORKFLOW,
            RELEASE_WORKFLOW,
        ),
        _command_center_collections(),
    )
