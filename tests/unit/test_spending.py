"""What Home says of the crew's cost: each day of the week, and why today stands out."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from keel import crew, improve
from keel.presets import install_tracker
from keel.store import Workspace

NOW = datetime.datetime(2026, 12, 25, 18, 0).astimezone()


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    ws = Workspace.init(tmp_path / ".keel", "Spending")
    install_tracker(ws)
    return ws


def spent(ws: Workspace, task: str, days_ago: int, cost: float, outcome: str = "done") -> None:
    at = (NOW - datetime.timedelta(days=days_ago, hours=1)).isoformat(timespec="seconds")
    path = crew.documents_path(ws.root, task) / "turns.jsonl"
    crew._append(path, {"at": at, "role": "worker", "cost": cost, "outcome": outcome})


def test_nothing_spent_says_nothing(ws: Workspace) -> None:
    assert improve.spending(ws, now=NOW) is None
    spent(ws, "old", 12, 5)
    assert improve.spending(ws, now=NOW) is None


def test_each_day_of_the_week_is_counted(ws: Workspace) -> None:
    for ago, cost in ((0, 1.5), (0, 0.5), (3, 2.0), (6, 1.0), (7, 9.0)):
        spent(ws, f"job-{ago}", ago, cost)
    found = improve.spending(ws, now=NOW)
    assert found is not None
    assert [d["cost"] for d in found["days"]] == [1.0, 0, 0, 2.0, 0, 0, 2.0]
    assert (found["week"], found["today"], found["jobs"]) == (5.0, 2.0, 3)


def test_a_spike_names_the_job_and_only_against_enough_days(ws: Workspace) -> None:
    spent(ws, "big", 0, 7, "failed")
    spent(ws, "small", 0, 1)
    spent(ws, "a", 1, 2)
    spent(ws, "b", 2, 2)
    found = improve.spending(ws, now=NOW)
    assert found is not None and found["spike"] is None
    spent(ws, "c", 9, 2)
    found = improve.spending(ws, now=NOW)
    assert found is not None and found["usual"] == 2
    assert found["spike"] == {"task": "big", "cost": 7, "failed": 1}


def test_another_project_has_its_own_numbers(ws: Workspace) -> None:
    spent(ws, "x", 0, 3)
    assert improve.spending(ws, "app", now=NOW) is None
