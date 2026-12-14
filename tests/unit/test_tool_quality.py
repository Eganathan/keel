"""The tool definitions are instructions to a model: keep them short, described, and findable by task."""

from __future__ import annotations

import pytest

from keel import toolsearch
from keel.toolspec import load_specs

SPECS = load_specs()
DOCS = [toolsearch.from_spec(s) for s in SPECS.values() if s.name != "find_tool"]


def test_every_tool_description_is_under_100_words() -> None:
    long = {
        n: len(s.description.split()) for n, s in SPECS.items() if len(s.description.split()) > 100
    }
    assert not long, f"shorten these (words): {long}"


def test_every_input_field_says_what_it_is() -> None:
    bare = [
        f"{s.name}.{field}"
        for s in SPECS.values()
        for field, schema in s.input_schema.get("properties", {}).items()
        if not str(schema.get("description", "")).strip()
    ]
    assert not bare, f"describe these fields: {bare}"


def test_every_tool_says_when_to_use_it_or_what_it_is_for() -> None:
    """A description that names no purpose gives the model nothing to match a task against."""
    for s in SPECS.values():
        assert len(s.description.split()) >= 12, s.name


# What a person says, and the tool that should be in the first three suggestions. Add a line when a task is missed.
TASKS = [
    ("what is in flight right now", "briefing"),
    ("where did we leave off last session", "briefing"),
    ("confirm that the work is live", "confirm"),
    ("start working on a todo", "start_item"),
    ("finish the todo and write the changelog row", "finish_item"),
    ("leave a note for the next session", "add_note"),
    ("move an item to testing", "move_item"),
    ("add a new todo", "add_item"),
    ("change the priority of an item", "update_item"),
    ("find everything about login", "search"),
    ("list all open todos in a project", "list_items"),
    ("show one item in full", "get_item"),
    ("check the workspace for problems", "doctor"),
    ("save a script I keep repeating", "draft_action"),
    ("what saved scripts can I run", "list_actions"),
    ("run a saved action", "run_action"),
    ("stop the local server", "stop_action"),
    ("switch off a skill", "set_switch"),
    ("disable an action", "set_switch"),
    ("what changed on an item and who did it", "get_history"),
    ("report a bug in keel", "draft_feedback"),
    ("make a pdf report", "render_report"),
    ("what is left to set up", "setup_status"),
    ("claim an item so nobody else works on it", "claim_item"),
    ("give up my claim", "release_item"),
    ("record that the tests passed", "record_verification"),
    ("create a new kind of collection", "add_collection"),
    ("which workflows exist and what moves they allow", "list_workflows"),
]


@pytest.mark.parametrize(("task", "expected"), TASKS)
def test_a_task_finds_its_tool_in_the_top_three(task: str, expected: str) -> None:
    top = [d.name for d in toolsearch.search(task, DOCS, 3)]
    assert expected in top, f"{task!r} -> {top}"


def test_most_tasks_find_their_tool_first() -> None:
    first = sum(
        1 for task, expected in TASKS if toolsearch.search(task, DOCS, 1)[0].name == expected
    )
    assert first / len(TASKS) >= 0.7, f"only {first} of {len(TASKS)} found first"


def test_every_search_hint_belongs_to_a_real_tool() -> None:
    assert set(toolsearch.HINTS) <= set(SPECS), sorted(set(toolsearch.HINTS) - set(SPECS))
