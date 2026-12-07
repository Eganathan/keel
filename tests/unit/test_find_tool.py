"""find_tool: say the task in plain words, get the few tools (and saved actions) that do it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel import toolsearch
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError
from keel.toolspec import load_specs


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    ws = Workspace.init(tmp_path / ".keel", "Find")
    install_tracker(ws)
    return Toolbox(ws, client="mcp")


def names(box: Toolbox, query: str, limit: int = 5) -> list[str]:
    return [r["name"] for r in box.call("find_tool", {"query": query, "limit": limit})["results"]]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("confirm that the work is live", "confirm"),
        ("what is in flight right now", "briefing"),
        ("add a progress note to a todo", "add_note"),
        ("finish the todo I was working on", "finish_item"),
        ("start working on a todo and claim it", "start_item"),
        ("save a script I keep repeating", "draft_action"),
        ("check the workspace for problems", "doctor"),
        ("find todos about login", "search"),
    ],
)
def test_a_task_in_plain_words_finds_the_right_tool_in_the_top_three(
    box: Toolbox, query: str, expected: str
) -> None:
    assert expected in names(box, query, 3), (query, names(box, query, 3))


def test_a_result_says_what_it_is_in_a_line_and_how_to_call_it(box: Toolbox) -> None:
    [first, *_] = box.call("find_tool", {"query": "confirm work is live"})["results"]
    assert first["kind"] == "tool" and first["name"] == "confirm" and first["tier"] == "write"
    assert len(first["summary"]) <= 160 and "arguments" in first and "match" in first["arguments"]


def test_the_answer_is_small_so_asking_never_costs_much(box: Toolbox) -> None:
    out = box.call("find_tool", {"query": "list every todo in a project", "limit": 5})
    assert len(json.dumps(out)) < 3000 and len(out["results"]) <= 5


def test_a_read_only_server_never_suggests_a_tool_it_does_not_offer(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / ".keel", "Read")
    install_tracker(ws)
    box = Toolbox(ws, read_only=True)
    found = names(box, "move an item to done and add a note", 10)
    offered = {t.name for t in box.tools()}
    assert found and set(found) <= offered
    assert "move_item" not in found


def test_a_saved_action_is_found_by_what_it_is_for(box: Toolbox) -> None:
    box.call(
        "draft_action",
        {
            "id": "tidy-branches",
            "title": "Tidy merged branches",
            "description": "Lists local git branches already merged into main so they can be deleted.",
            "tier": "read",
            "script": "print('{}')\n",
        },
    )
    [hit, *_] = box.call("find_tool", {"query": "clean up merged git branches"})["results"]
    assert hit["kind"] == "action" and hit["name"] == "tidy-branches"
    assert (
        "approve" in hit["how"] and "waiting" in hit["status"]
    )  # not approved yet, and it says what to do


def test_nothing_matching_says_so_and_points_to_the_guide(box: Toolbox) -> None:
    out = box.call("find_tool", {"query": "qwertyuiop zxcvbnm"})
    assert out["results"] == [] and "agent-guide" in out["tip"]


def test_a_query_that_is_only_filler_words_is_refused_in_plain_words(box: Toolbox) -> None:
    with pytest.raises(ToolError):
        box.call("find_tool", {"query": "a"})


def test_the_ranking_is_deterministic(box: Toolbox) -> None:
    assert names(box, "work with todos") == names(box, "work with todos")


def test_the_search_itself_knows_every_tool_spec() -> None:
    specs = list(load_specs().values())
    hits = toolsearch.search(
        "move an item along its workflow", [toolsearch.from_spec(s) for s in specs], 3
    )
    assert hits[0].name in {"move_item", "start_item", "finish_item"}


def test_a_tool_the_server_does_not_offer_is_not_suggested(box: Toolbox) -> None:
    """send_message exists only once a connector is set up and outbound is on."""
    assert "send_message" not in names(box, "send a message to my team", 10)
