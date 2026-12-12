from __future__ import annotations

import datetime
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.briefing import briefing
from keel.briefing_text import render
from keel.model import Collection
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError
from keel.work import live_claim

T0 = datetime.datetime(2026, 12, 4, 10, 0, tzinfo=datetime.UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime.datetime:
        return self.now


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Claims")
    install_tracker(workspace)
    workspace.add_item(make_item("x", collection="todos", title="X", fields={}))
    return workspace


@pytest.fixture
def clock() -> Clock:
    return Clock()


def box(ws: Workspace, client: str, clock: Clock) -> Toolbox:
    toolbox = Toolbox(ws, client=client)
    toolbox.clock = clock
    return toolbox


def edit(toolbox: Toolbox, **extra: object) -> dict[str, object]:
    result: dict[str, object] = toolbox.call(
        "update_item", {"collection": "todos", "id": "x", "title": "Changed"} | extra
    )
    return result


def test_a_claim_is_recorded_with_who_and_until_when(ws: Workspace, clock: Clock) -> None:
    claimed = box(ws, "alice", clock).call("claim_item", {"collection": "todos", "id": "x"})
    assert claimed["fields"]["claimed_by"] == "alice"
    assert claimed["fields"]["claim_expires"].startswith(
        "2026-12-04T14:00"
    )  # four hours by default
    holder = live_claim(ws.get_item("todos", "x"), clock.now)
    assert holder is not None and holder[0] == "alice"
    longer = box(ws, "alice", clock).call(
        "claim_item", {"collection": "todos", "id": "x", "minutes": 30}
    )
    assert longer["fields"]["claim_expires"].startswith(
        "2026-12-04T10:30"
    )  # the holder may change it


def test_someone_else_editing_or_moving_a_held_item_is_refused_with_the_holder_and_time(
    ws: Workspace, clock: Clock
) -> None:
    box(ws, "alice", clock).call("claim_item", {"collection": "todos", "id": "x"})
    bob = box(ws, "bob", clock)
    for call in (
        lambda: edit(bob),
        lambda: bob.call(
            "move_item", {"collection": "todos", "id": "x", "to_state": "in-progress"}
        ),
        lambda: bob.call("claim_item", {"collection": "todos", "id": "x"}),
        lambda: bob.call(
            "batch",
            {
                "operations": [
                    {
                        "op": "update_item",
                        "arguments": {"collection": "todos", "id": "x", "title": "Z"},
                    }
                ]
            },
        ),
    ):
        with pytest.raises(ToolError) as caught:
            call()
        message = str(caught.value)
        assert "claimed by alice" in message and "14:00" in message and "force" in message
    assert ws.get_item("todos", "x").title == "X"
    assert edit(box(ws, "alice", clock))["title"] == "Changed"  # the holder is not blocked


def test_force_overrides_a_claim_and_an_expired_claim_blocks_nobody(
    ws: Workspace, clock: Clock
) -> None:
    box(ws, "alice", clock).call("claim_item", {"collection": "todos", "id": "x"})
    bob = box(ws, "bob", clock)
    assert edit(bob, force=True)["title"] == "Changed"
    clock.now = T0 + datetime.timedelta(hours=5)
    assert live_claim(ws.get_item("todos", "x"), clock.now) is None
    assert (
        bob.call("claim_item", {"collection": "todos", "id": "x"})["fields"]["claimed_by"] == "bob"
    )


def test_release_is_for_the_holder_or_forced(ws: Workspace, clock: Clock) -> None:
    box(ws, "alice", clock).call("claim_item", {"collection": "todos", "id": "x"})
    with pytest.raises(ToolError):
        box(ws, "bob", clock).call("release_item", {"collection": "todos", "id": "x"})
    box(ws, "alice", clock).call("release_item", {"collection": "todos", "id": "x"})
    assert "claimed_by" not in ws.get_item("todos", "x").fields
    assert edit(box(ws, "bob", clock))["title"] == "Changed"
    box(ws, "alice", clock).call("claim_item", {"collection": "todos", "id": "x"})
    box(ws, "bob", clock).call("release_item", {"collection": "todos", "id": "x", "force": True})
    assert live_claim(ws.get_item("todos", "x"), clock.now) is None


def test_the_actor_can_be_named_in_the_environment_so_two_sessions_differ(
    ws: Workspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_ACTOR", "session-1")
    first = box(ws, "cli", clock)
    first.call("claim_item", {"collection": "todos", "id": "x"})
    monkeypatch.setenv("KEEL_ACTOR", "session-2")
    with pytest.raises(ToolError) as caught:
        edit(box(ws, "cli", clock))
    assert "session-1" in str(caught.value)


def test_a_claim_is_visible_in_the_briefing(ws: Workspace, clock: Clock) -> None:
    toolbox = box(ws, "alice", clock)
    toolbox.call("move_item", {"collection": "todos", "id": "x", "to_state": "in-progress"})
    toolbox.call("claim_item", {"collection": "todos", "id": "x"})
    text = "\n".join(render(briefing(ws, None, now=clock.now)))
    assert "x: X (claimed by alice)" in text
    clock.now = T0 + datetime.timedelta(hours=5)
    assert "claimed by" not in "\n".join(render(briefing(ws, None, now=clock.now)))


def test_the_tools_are_writes_and_a_collection_without_claim_fields_gets_them(
    ws: Workspace, clock: Clock
) -> None:
    names = {t.name for t in Toolbox(ws, read_only=True).tools()}
    assert not {"claim_item", "release_item"} & names
    ws.create_collection(Collection("plain", "Plain", "No work fields."))
    ws.add_item(make_item("p", collection="plain", title="P", fields={}))
    claimed_item = box(ws, "alice", clock).call("claim_item", {"collection": "plain", "id": "p"})
    assert (
        claimed_item["fields"]["claimed_by"] == "alice"
    )  # the optional fields were added, nothing refused


def test_claim_and_release_from_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from keel.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["add", "todos", "x", "--title", "X", "--description", "d"]) == 0
    monkeypatch.setenv("KEEL_ACTOR", "alice")
    capsys.readouterr()
    assert main(["claim", "todos", "x", "--minutes", "60"]) == 0
    assert "claimed_by: alice" in capsys.readouterr().out
    assert main(["list", "todos"]) == 0 and "(claimed by alice)" in capsys.readouterr().out
    monkeypatch.setenv("KEEL_ACTOR", "bob")
    assert main(["update", "todos", "x", "--title", "Y"]) == 1
    assert "claimed by alice" in capsys.readouterr().err
    assert main(["update", "todos", "x", "--title", "Forced", "--force"]) == 0
    assert (
        main(["update", "todos", "x", "--force"]) == 1
    )  # --force alone is still "nothing to change"
    assert main(["release", "todos", "x", "--force"]) == 0
    assert main(["update", "todos", "x", "--title", "Y"]) == 0


def test_an_agent_that_did_not_name_itself_is_not_blocked_by_its_own_claim_across_channels(
    ws: Workspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One agent session reaches Keel through the MCP server (actor mcp-<pid>) and through the command line
    (actor cli). Neither named itself, so they are the same unnamed agent, not two rivals."""
    monkeypatch.delenv("KEEL_ACTOR", raising=False)
    via_mcp = Toolbox(ws, client="mcp")
    via_mcp.clock = clock
    via_mcp.call("claim_item", {"collection": "todos", "id": "x"})
    assert via_mcp.actor.startswith("mcp-")
    via_cli = box(ws, "cli", clock)
    result = edit(via_cli)  # the same session, a moment later, from its shell
    assert result["title"] == "Changed"


def test_named_sessions_still_protect_each_others_claims(
    ws: Workspace, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_ACTOR", "alice")
    box(ws, "mcp", clock).call("claim_item", {"collection": "todos", "id": "x"})
    monkeypatch.setenv("KEEL_ACTOR", "bob")
    with pytest.raises(ToolError) as caught:
        edit(box(ws, "cli", clock))
    assert "claimed by alice" in str(caught.value)
