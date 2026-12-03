from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.briefing import briefing
from keel.briefing_text import PRIORITIES, estimate_tokens, render
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Budget test")
    install_tracker(workspace)
    for n in range(6):  # open
        workspace.add_item(
            make_item(f"open-{n}", collection="todos", title=f"Open thing {n}", fields={})
        )
    for n in range(4):  # in flight
        item = make_item(f"fly-{n}", collection="todos", title=f"Flying thing {n}", fields={})
        workspace.add_item(item)
        workspace.move("todos", f"fly-{n}", "in-progress")
    workspace.add_item(make_item("fin", collection="todos", title="Finished thing", fields={}))
    for state in ("in-progress", "testing", "done"):
        workspace.move("todos", "fin", state)
    return workspace


def lines(ws: Workspace, budget: int | None = None) -> list[str]:
    return render(briefing(ws, None), budget=budget)


def test_without_a_budget_everything_is_shown(ws: Workspace) -> None:
    text = "\n".join(lines(ws))
    assert "Flying thing 0" in text and "Open thing 0" in text and "Done: 1" in text
    assert "left out" not in text


def test_a_generous_budget_changes_nothing(ws: Workspace) -> None:
    assert lines(ws, budget=100_000) == lines(ws)


def test_a_tight_budget_keeps_in_flight_work_and_drops_the_rest_in_priority_order(
    ws: Workspace,
) -> None:
    full = lines(ws)
    tight = lines(ws, budget=estimate_tokens("\n".join(full)) - 5)
    text = "\n".join(tight)
    assert "Flying thing 0" in text  # in-flight work is the last thing to go
    assert "Done: 1" not in text  # the lowest priority goes first
    assert "left out to fit the budget" in tight[-1] and "keel briefing" in tight[-1]
    assert estimate_tokens(text) < estimate_tokens("\n".join(full))


def test_a_very_small_budget_still_keeps_the_header_and_in_flight_work(ws: Workspace) -> None:
    text = "\n".join(lines(ws, budget=1))
    assert text.startswith("Keel: Budget test") and "Flying thing 3" in text
    assert "Open thing 0" not in text


def test_no_section_title_is_left_without_its_lines(ws: Workspace) -> None:
    out = lines(ws, budget=1)
    for index, line in enumerate(out[:-1]):
        if line and not line.startswith((" ", "Keel:", "(")):
            assert out[index + 1].startswith(" "), f"{line!r} has nothing under it"


def test_the_order_of_what_is_cut_is_one_list_that_can_be_reordered() -> None:
    assert (
        PRIORITIES["header"]
        < PRIORITIES["in-flight"]
        < PRIORITIES["open"]
        < PRIORITIES["projects"]
        < PRIORITIES["done"]
    )
    assert estimate_tokens("a" * 400) == 100
