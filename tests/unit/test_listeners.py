"""Listeners: an approved action can answer an event (a move, an add, an update, a session starting). An advising one adds
a message to what the agent gets back; a blocking one, on a `before_` event, can stop the action. Nothing unapproved
runs, a crashing script never blocks, and a script cannot start another."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.helpers import make_item

from keel import actions
from keel.errors import KeelError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    ws = Workspace.init(tmp_path / ".keel", "Listeners")
    install_tracker(ws)
    ws.add_item(make_item("a", collection="todos", title="A", fields={"project": "web"}))
    ws.add_item(make_item("b", collection="todos", title="B", fields={"project": "web"}))
    return Toolbox(ws, client="mcp")


def action(
    box: Toolbox,
    name: str,
    script: str,
    *,
    on: str = "after_move",
    mode: str = "advise",
    match: str = "",
    approve: bool = True,
) -> None:
    folder = box.workspace.root / "actions"
    folder.mkdir(exist_ok=True)
    head = f"---\ntitle: {name}\ndescription: A test listener.\ntier: read\nrun: {name}.py\non: {on}\nmode: {mode}\n"
    (folder / f"{name}.md").write_text(
        head + (f"match: {match}\n" if match else "") + "---\nBody.\n", encoding="utf-8"
    )
    (folder / f"{name}.py").write_text(script, encoding="utf-8")
    if approve:
        actions.approve(box.workspace.root, name)


SAY = "import json\nprint(json.dumps({'message': 'two items are already waiting'}))\n"
BLOCK = (
    "import json\nprint(json.dumps({'block': True, 'reason': 'two items are already waiting'}))\n"
)
CRASH = "import sys\nsys.exit(5)\n"


def state(box: Toolbox, item: str = "a") -> str | None:
    return box.workspace.get_item("todos", item).state


def move(box: Toolbox, item: str = "a", to: str = "in-progress") -> dict[str, Any]:
    result: dict[str, Any] = box.call(
        "move_item", {"collection": "todos", "id": item, "to_state": to}
    )
    return result


def step(item: str, to: str) -> dict[str, Any]:
    return {"op": "move_item", "arguments": {"collection": "todos", "id": item, "to_state": to}}


def test_an_advising_listener_adds_its_message_to_the_result(box: Toolbox) -> None:
    action(box, "note", SAY)
    result = move(box)
    assert result["state"] == "in-progress"
    assert result["actions"] == [{"action": "note", "message": "two items are already waiting"}]


def test_a_blocking_listener_stops_the_move_and_says_why(box: Toolbox) -> None:
    action(box, "guard", BLOCK, on="before_move", mode="block")
    with pytest.raises(KeelError) as caught:
        move(box)
    assert caught.value.code == "blocked_by_action" and "two items are already waiting" in str(
        caught.value
    )
    assert caught.value.detail["action"] == "guard" and state(box) == "open"


def test_a_block_cannot_be_walked_around_through_start_finish_or_through(box: Toolbox) -> None:
    action(box, "guard", BLOCK, on="before_move", mode="block", match="to=in-progress")
    with pytest.raises(KeelError):
        box.call("start_item", {"collection": "todos", "id": "a"})
    with pytest.raises(KeelError):
        box.call(
            "move_item", {"collection": "todos", "id": "a", "to_state": "done", "through": True}
        )
    assert state(box) == "open"


def test_a_block_inside_a_batch_puts_the_whole_batch_back(box: Toolbox) -> None:
    action(box, "guard", BLOCK, on="before_move", mode="block", match="id=b")
    operations = [step("a", "in-progress"), step("b", "in-progress")]
    with pytest.raises(KeelError) as caught:
        box.call("batch", {"operations": operations})
    assert "blocked by action guard" in str(
        caught.value
    )  # the listener's refusal, not a malformed batch
    assert state(box, "a") == "open" and state(box, "b") == "open"


def test_a_listener_that_only_advises_cannot_block_even_if_it_says_so(box: Toolbox) -> None:
    action(box, "soft", BLOCK, on="before_move", mode="advise")
    result = move(box)
    assert result["state"] == "in-progress" and result["actions"][0]["action"] == "soft"


def test_a_crashing_blocker_lets_the_move_through_with_a_warning(box: Toolbox) -> None:
    action(box, "broken", CRASH, on="before_move", mode="block")
    result = move(box)
    assert result["state"] == "in-progress"
    assert (
        result["actions"][0]["action"] == "broken" and "failed" in result["actions"][0]["warning"]
    )


def test_nothing_unapproved_or_changed_listens(box: Toolbox) -> None:
    action(box, "waiting", BLOCK, on="before_move", mode="block", approve=False)
    assert "actions" not in move(box)
    action(box, "edited", BLOCK, on="before_move", mode="block")
    (box.workspace.root / "actions" / "edited.py").write_text(
        BLOCK + "# changed\n", encoding="utf-8"
    )
    assert "actions" not in move(box, "b")


def test_match_narrows_which_events_a_listener_hears(box: Toolbox) -> None:
    action(box, "only-testing", SAY, match="collection=todos, to=testing")
    assert "actions" not in move(box)  # to in-progress: no match
    assert move(box, "a", "testing")["actions"][0]["action"] == "only-testing"
    action(box, "other-collection", SAY, match="collection=rcas")
    assert [n["action"] for n in move(box, "b", "in-progress").get("actions", [])] == []


def test_a_dry_run_asks_the_blockers_but_runs_no_after_listeners(box: Toolbox) -> None:
    action(box, "guard", BLOCK, on="before_move", mode="block")
    action(box, "after", SAY)
    with pytest.raises(KeelError):
        box.call(
            "move_item",
            {"collection": "todos", "id": "a", "to_state": "in-progress", "dry_run": True},
        )
    usage = json.loads((box.workspace.root / "local" / "action-usage.json").read_text())
    assert "after" not in usage and state(box) == "open"


def test_a_script_cannot_start_listeners_of_its_own(
    box: Toolbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    action(box, "note", SAY)
    monkeypatch.setenv("KEEL_PLUGIN", "something-else")  # what a running action's environment says
    assert "actions" not in move(box)


def test_after_add_and_after_update_listeners_hear_them(box: Toolbox) -> None:
    action(box, "added", SAY, on="after_add")
    action(box, "updated", SAY, on="after_update")
    added = box.call(
        "add_item", {"collection": "todos", "id": "c", "title": "C", "description": "d"}
    )
    assert [n["action"] for n in added["actions"]] == ["added"]
    updated = box.call("update_item", {"collection": "todos", "id": "c", "title": "C2"})
    assert [n["action"] for n in updated["actions"]] == ["updated"]


def test_after_events_of_a_batch_fire_only_once_it_has_committed(box: Toolbox) -> None:
    action(box, "after", SAY)
    bad = [
        {"op": "move", "collection": "todos", "id": "a", "to_state": "in-progress"},
        {
            "op": "move",
            "collection": "todos",
            "id": "b",
            "to_state": "done",
        },  # not allowed from open
    ]
    with pytest.raises(KeelError):
        box.call("batch", {"operations": bad})
    assert not (
        box.workspace.root / "local" / "action-usage.json"
    ).exists()  # nothing was announced, nothing ran
    good = [step("a", "in-progress")]
    box.call("batch", {"operations": good})
    assert (
        json.loads((box.workspace.root / "local" / "action-usage.json").read_text())["after"][
            "runs"
        ]
        == 1
    )


def test_the_event_a_script_receives_names_the_item_and_the_move(box: Toolbox) -> None:
    dump = box.workspace.root / "event.json"
    action(
        box,
        "spy",
        f"import json,sys\nopen({str(dump)!r},'w').write(json.dumps(json.load(sys.stdin)))\n",
    )
    move(box)
    event = json.loads(dump.read_text())["event"]
    assert event["event"] == "after_move" and event["collection"] == "todos" and event["id"] == "a"
    assert (event["from"], event["to"], event["project"]) == ("open", "in-progress", "web")
    assert event["item"]["title"] == "A" and event["workspace"] == str(box.workspace.root)


def test_session_start_lines_join_the_briefing_for_an_agent_but_not_the_web_page(
    box: Toolbox,
) -> None:
    action(
        box,
        "repos",
        "import json\nprint(json.dumps({'lines': ['android: main, clean', 'ios: feature/x, 3 uncommitted']}))\n",
        on="session_start",
    )
    agent = box.call("briefing", {"all_projects": True})
    assert agent["actions"] == [
        {
            "action": "repos",
            "title": "repos",
            "lines": ["android: main, clean", "ios: feature/x, 3 uncommitted"],
        }
    ]
    web = Toolbox(box.workspace, client="ui").call("briefing", {"all_projects": True})
    assert "actions" not in web  # opening a page must not run scripts


def test_session_start_output_is_capped_and_a_failure_is_just_left_out(box: Toolbox) -> None:
    long_lines = json.dumps({"lines": [f"line {n} " + "x" * 400 for n in range(20)]})
    action(box, "wordy", f"print({long_lines!r})\n", on="session_start")
    action(box, "broken", CRASH, on="session_start")
    [section] = box.call("briefing", {"all_projects": True})["actions"]
    assert section["action"] == "wordy" and len(section["lines"]) == actions.SESSION_LINES
    assert all(len(line) <= actions.LINE_LIMIT for line in section["lines"])


def test_the_briefing_text_shows_action_lines(box: Toolbox) -> None:
    from keel.briefing_text import render

    action(box, "repos", "print('android: main, clean')\n", on="session_start")
    text = "\n".join(render(box.call("briefing", {"all_projects": True})))
    assert "repos" in text and "android: main, clean" in text


def test_a_blocking_action_must_listen_to_a_before_event_and_match_keys_are_known(
    box: Toolbox,
) -> None:
    action(box, "bad-block", BLOCK, on="after_move", mode="block", approve=False)
    action(box, "bad-key", SAY, match="colour=red", approve=False)
    rows = {r.id: r for r in actions.listing(box.workspace.root)}
    assert rows["bad-block"].status == "invalid" and "before_" in (rows["bad-block"].problem or "")
    assert rows["bad-key"].status == "invalid" and "colour" in (rows["bad-key"].problem or "")
