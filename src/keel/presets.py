"""Presets: starter collections and workflows a team can install, edit or ignore. They are data, not code."""

from __future__ import annotations

from keel.model import Collection, FieldDef
from keel.store import Workspace
from keel.workflow import ANY, Move, Rule, State, Workflow


def _todo_workflow(definition_of_done: bool) -> Workflow:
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
    )
    return Workflow(
        id="todo",
        title="Todo",
        description="open, in progress, testing, done. Done items can be reopened.",
        states=(
            State("open", "Open", initial=True),
            State("in-progress", "In progress"),
            State("testing", "Testing"),
            State("done", "Done", final=True),
        ),
        moves=(
            Move("open", "in-progress"),
            Move("in-progress", "testing", to_testing_rules),
            Move("testing", "done"),
            Move("testing", "in-progress"),
            Move("done", "open"),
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


def install_tracker(workspace: Workspace, *, definition_of_done: bool = False) -> None:
    """Todos, RCAs, releases and a changelog, each with a workflow, plus projects and docs.

    With `definition_of_done`, moving a todo to testing needs a changelog entry whose `todo` field names it.
    Running it again is safe: existing workflows and collections are kept, and a collection only gains the
    preset's fields it does not have yet (nothing is changed or removed).
    """
    existing_workflows = {w.id for w in workspace.list_workflows()}
    for workflow in (_todo_workflow(definition_of_done), RCA_WORKFLOW, RELEASE_WORKFLOW):
        if workflow.id not in existing_workflows:
            workspace.create_workflow(workflow)
    existing_collections = {c.id for c in workspace.list_collections()}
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
    for collection in collections:
        if collection.id not in existing_collections:
            workspace.create_collection(collection)
        else:
            workspace.add_missing_fields(collection.id, collection.fields)
