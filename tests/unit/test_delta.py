from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.delta import changes_lines, diff, since_last, take_snapshot
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Delta test")
    install_tracker(workspace)
    workspace.add_item(make_item("a", collection="todos", title="Alpha", fields={}))
    workspace.add_item(make_item("b", collection="todos", title="Beta", fields={}))
    return workspace


def test_the_first_look_has_nothing_to_compare_with_and_the_next_shows_only_what_changed(
    ws: Workspace,
) -> None:
    assert since_last(ws, None, "hook") == []  # nothing earlier: no changes to report
    ws.add_item(make_item("c", collection="todos", title="Gamma", fields={}))
    ws.move("todos", "a", "in-progress")
    ws.delete_item("todos", "b")
    lines = since_last(ws, None, "hook")
    text = "\n".join(lines)
    assert lines[0].startswith("Changes since your last session")
    assert "new: todos/c [open] Gamma" in text
    assert "moved: todos/a: open → in-progress" in text
    assert "gone: todos/b" in text
    assert "todos/a [open]" not in text  # an unchanged item is not repeated


def test_nothing_changed_is_said_in_one_line(ws: Workspace) -> None:
    since_last(ws, None, "hook")
    lines = since_last(ws, None, "hook")
    assert len(lines) == 1 and "Nothing changed" in lines[0]


def test_each_client_and_scope_keeps_its_own_record(ws: Workspace) -> None:
    since_last(ws, None, "hook")
    ws.add_item(make_item("c", collection="todos", title="Gamma", fields={}))
    assert since_last(ws, None, "someone-else") == []  # a different client has seen nothing yet
    assert "new: todos/c" in "\n".join(since_last(ws, None, "hook"))


def test_the_record_is_local_value_free_and_a_broken_one_is_ignored(ws: Workspace) -> None:
    since_last(ws, None, "hook")
    path = ws.root / "local" / "briefing-seen.json"
    assert (
        path.is_file() and "Alpha" in path.read_text()
    )  # titles only, in the git-ignored local folder
    path.write_text("{ nope", encoding="utf-8")
    assert since_last(ws, None, "hook") == []  # a damaged record is a first look, not a crash


def test_a_long_list_of_changes_is_capped(ws: Workspace) -> None:
    old = take_snapshot(ws, None)
    for n in range(30):
        ws.add_item(make_item(f"n{n}", collection="todos", title=f"New {n}", fields={}))
    lines = changes_lines(diff(old, take_snapshot(ws, None)), "earlier")
    assert len(lines) <= 14 and "more" in lines[-1]


def test_sensitive_collections_never_leak_titles_into_the_changes(ws: Workspace) -> None:
    from keel.model import Collection

    ws.create_collection(Collection("vault", "Vault", "Secrets.", sensitive=True, workflow="todo"))
    old = take_snapshot(ws, None)
    ws.add_item(make_item("k", collection="vault", title="Production root login", fields={}))
    text = "\n".join(changes_lines(diff(old, take_snapshot(ws, None)), "earlier"))
    assert "vault/k" in text and "Production root login" not in text


def test_the_hook_defaults_to_a_budget_and_since_last_prepends_the_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["add", "todos", "a", "--title", "Alpha", "--description", "x"]) == 0
    capsys.readouterr()

    def hook(*extra: str) -> str:
        assert main(["briefing", "--hook", *extra]) == 0
        return str(json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"])

    assert "Changes since" not in hook("--since-last")  # the first session has nothing to compare
    assert main(["add", "todos", "b", "--title", "Beta", "--description", "x"]) == 0
    capsys.readouterr()
    text = hook("--since-last")
    assert text.index("Changes since your last session") < text.index(
        "Keel: "
    )  # the changes come first
    assert "new: todos/b" in text and "Alpha" in text  # and the full picture follows
    assert "Changes since" not in hook()  # without the flag nothing is compared or recorded
    assert "left out" not in hook("--budget", "100000")


def test_since_last_works_on_the_plain_briefing_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["briefing", "--since-last", "--budget", "50"]) == 0
    capsys.readouterr()
    assert main(["add", "todos", "a", "--title", "Alpha", "--description", "x"]) == 0
    capsys.readouterr()
    assert main(["briefing", "--since-last"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Changes since your last session") and "new: todos/a" in out
