"""Compaction: old finished items leave the working set for a monthly summary and an archive; nothing is lost."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel import compact
from keel.cli import main
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    root = tmp_path / "ws"
    assert main(["init", str(root), "--preset", "tracker"]) == 0
    for name, parent in (("old", None), ("fresh", None), ("waiting", None), ("child", "waiting")):
        args = [
            "add",
            "todos",
            name,
            "--title",
            f"The {name} one",
            "--description",
            "d",
            "-w",
            str(root),
            "--field",
            "drop_reason=not needed",
        ]
        assert main(args + (["--parent", parent] if parent else [])) == 0
    workspace = Workspace.open(root)
    for name in ("old", "fresh", "waiting"):
        workspace.move_through("todos", name, "dropped")
    return Workspace.open(root)


def age(ws: Workspace, *names: str) -> None:
    from dataclasses import replace

    for name in names:
        ws.update_item(replace(ws.get_item("todos", name), state_since="2026-01-15"))


def ids(ws: Workspace) -> set[str]:
    return {item.id for item in ws.list_items("todos")}


def test_a_dry_run_moves_nothing(ws: Workspace) -> None:
    age(ws, "old", "waiting")
    assert [e.ref for e in compact.due(ws)] == ["todos/old"]  # waiting still has a sub-item
    assert ids(ws) == {"old", "fresh", "waiting", "child"} and not (ws.root / "archive").exists()


def test_old_finished_items_go_to_the_archive_and_a_monthly_summary(ws: Workspace) -> None:
    age(ws, "old")
    assert main(["compact", "--apply", "-w", str(ws.root)]) == 0
    assert "old" not in ids(ws) and (ws.root / "archive" / "todos" / "old.json").is_file()
    summary = (ws.root / "history" / "2026-01-hub.md").read_text()
    assert "todos/old: The old one (dropped 2026-01-15)" in summary
    assert main(["doctor", "-w", str(ws.root)]) == 0


def test_an_item_can_be_restored(ws: Workspace) -> None:
    age(ws, "old")
    compact.apply(ws, compact.due(ws))
    before = (ws.root / "archive" / "todos" / "old.json").read_bytes()
    assert main(["compact", "--restore", "todos/old", "-w", str(ws.root)]) == 0
    assert (
        "old" in ids(ws) and (ws.root / "collections/todos/items/old.json").read_bytes() == before
    )
    assert "todos/old:" not in (ws.root / "history" / "2026-01-hub.md").read_text()
    assert main(["compact", "--restore", "todos/old", "-w", str(ws.root)]) != 0


def test_recent_and_unfinished_items_stay(ws: Workspace) -> None:
    assert compact.due(ws) == []
    assert [e.ref for e in compact.due(ws, days=0)] == ["todos/fresh", "todos/old"]


def test_what_an_item_says_cannot_move_the_summary_or_add_lines_to_it(ws: Workspace) -> None:
    age(ws, "old")
    path = ws.item_file("todos", "old")
    item = json.loads(path.read_text(encoding="utf-8"))
    item["fields"]["project"] = "a/../../../outside"
    item["title"] = "The old one\n- a line of its own"
    path.write_text(json.dumps(item), encoding="utf-8")
    ws = Workspace.open(ws.root)
    compact.apply(ws, compact.due(ws))
    assert not list(ws.root.parent.rglob("outside.md"))
    (summary,) = (ws.root / "history").glob("*.md")
    assert summary.name.endswith("-hub.md")
    assert "\n- a line of its own" not in summary.read_text(encoding="utf-8")
