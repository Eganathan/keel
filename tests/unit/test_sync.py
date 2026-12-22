"""Save and sync: two machines, one remote, real git. Nothing reaches a network."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_bare, make_project, make_repo, run
from tests.helpers import make_item

from keel import private, sync
from keel.errors import ConflictError
from keel.store import Workspace

pytestmark = pytest.mark.usefixtures("git_identity")
_ = git_identity


def add_todo(ws: Workspace, item_id: str, title: str = "A todo") -> None:
    ws.add_item(make_item(item_id, collection="todos", title=title, description="x", fields={}))


def todo_ids(ws: Workspace) -> set[str]:
    return {p.stem for p in (ws.root / "collections" / "todos" / "items").glob("*.json")}


class Machines:
    """Machine A made the workspace and pushed it; machine B cloned it."""

    def __init__(self, tmp_path: Path) -> None:
        self.bare = make_bare(tmp_path / "remote.git")
        self.a_project, self.a = make_project(tmp_path / "a")
        private.apply(self.a, private.plan(self.a), remote=str(self.bare))
        sync.run(self.a)
        self.b_project = make_repo(tmp_path / "b" / "app")
        private.clone(self.b_project, str(self.bare))
        self.b = Workspace.open(self.b_project / ".keel")
        self.tmp = tmp_path

    def third(self) -> Path:
        """A plain clone of the remote, to write what a careless or hostile machine might push."""
        folder = self.tmp / "third"
        if not folder.exists():
            run(self.tmp, "clone", "-q", str(self.bare), str(folder))
        return folder


@pytest.fixture
def machines(tmp_path: Path) -> Machines:
    return Machines(tmp_path)


def push_from_third(machines: Machines, message: str = "x") -> None:
    third = machines.third()
    run(third, "add", "-A", "-f")
    run(third, "commit", "-q", "-m", message)
    run(third, "push", "-q", "origin", "main")


def test_it_says_why_sync_is_not_possible(tmp_path: Path) -> None:
    project, ws = make_project(tmp_path / "solo")
    assert "not in a repository of its own" in (sync.status(ws).problem or "")
    private.apply(ws, private.plan(ws))
    assert "no remote" in (sync.status(ws).problem or "")
    with pytest.raises(ConflictError, match="no remote"):
        sync.preview(ws)


def test_save_commits_what_changed_with_a_short_summary(machines: Machines) -> None:
    add_todo(machines.a, "one")
    add_todo(machines.a, "two")
    saved = sync.save(machines.a)
    assert saved.committed and saved.message == "Keel: todos: 2 added"
    assert run(machines.a.root, "log", "-1", "--format=%s") == "Keel: todos: 2 added"
    assert not sync.save(machines.a).committed  # nothing left to save


def test_save_takes_the_persons_own_words(machines: Machines) -> None:
    add_todo(machines.a, "one")
    assert sync.save(machines.a, "before the trip").message == "before the trip"


def test_local_state_is_never_saved(machines: Machines) -> None:
    (machines.a.root / "local").mkdir(exist_ok=True)
    (machines.a.root / "local" / "audit.jsonl").write_text("{}\n")
    add_todo(machines.a, "one")
    sync.save(machines.a)
    assert run(machines.a.root, "ls-files", "--", "local") == ""


def test_the_first_sync_sends_the_workspace_to_an_empty_remote(machines: Machines) -> None:
    assert "main" in run(machines.bare, "branch", "--list")
    assert sync.status(machines.a).behind == 0


def test_a_preview_says_what_comes_in_and_changes_nothing(machines: Machines) -> None:
    add_todo(machines.b, "from-b")
    sync.run(machines.b)
    before = run(machines.a.root, "rev-parse", "HEAD")
    seen = sync.preview(machines.a)
    assert seen.commits_in == 1 and seen.incoming == ["todos: 1 added"]
    assert run(machines.a.root, "rev-parse", "HEAD") == before
    assert "from-b" not in todo_ids(machines.a)


def test_different_items_on_two_machines_merge_without_a_word(machines: Machines) -> None:
    add_todo(machines.a, "from-a")
    add_todo(machines.b, "from-b")
    sync.run(machines.a)
    notes = sync.run(machines.b)  # brings a's in (a merge), sends its own
    assert any("merged" in n for n in notes) and any("sent to" in n for n in notes)
    assert {"from-a", "from-b"} <= todo_ids(machines.b)
    sync.run(machines.a)
    assert {"from-a", "from-b"} <= todo_ids(machines.a)


def test_a_fast_forward_is_named(machines: Machines) -> None:
    add_todo(machines.b, "from-b")
    sync.run(machines.b)
    notes = sync.run(machines.a)
    assert any("fast-forward" in n for n in notes)
    assert "from-b" in todo_ids(machines.a)


def test_the_same_item_changed_twice_stops_and_changes_nothing(machines: Machines) -> None:
    add_todo(machines.a, "shared", "first")
    sync.run(machines.a)
    sync.run(machines.b)
    for ws, title in ((machines.a, "a's title"), (machines.b, "b's title")):
        ws.update_item(replace(ws.get_item("todos", "shared"), title=title))
    sync.run(machines.a)
    with pytest.raises(ConflictError, match="same item changed on both machines: shared"):
        sync.run(machines.b)
    assert run(machines.b.root, "status", "--porcelain") == ""  # no half-finished merge
    assert not (machines.b.root / ".git" / "MERGE_HEAD").exists()
    assert machines.b.get_item("todos", "shared").title == "b's title"
    assert run(machines.b.root, "log", "-1", "--format=%s").startswith(
        "Keel: "
    )  # its own save only
    assert "b's title" not in run(machines.bare, "show", "main:collections/todos/items/shared.json")


def test_what_comes_in_is_checked_and_sent_back_if_it_is_worse(machines: Machines) -> None:
    third = machines.third()
    (third / "collections" / "todos" / "items").mkdir(parents=True, exist_ok=True)
    (third / "collections" / "todos" / "items" / "broken.json").write_text("{not json")
    push_from_third(machines)
    before = run(machines.a.root, "rev-parse", "HEAD")
    with pytest.raises(ConflictError, match="failed the doctor"):
        sync.run(machines.a)
    assert run(machines.a.root, "rev-parse", "HEAD") == before
    assert not (machines.a.root / "collections" / "todos" / "items" / "broken.json").exists()


def test_a_symbolic_link_in_incoming_data_is_refused(machines: Machines) -> None:
    third = machines.third()
    link = third / "collections" / "todos" / "items" / "evil.json"
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink("/etc/hosts", link)
    push_from_third(machines)
    before = run(machines.a.root, "rev-parse", "HEAD")
    with pytest.raises(ConflictError, match="symbolic link"):
        sync.run(machines.a)
    assert run(machines.a.root, "rev-parse", "HEAD") == before


def test_a_remote_that_holds_local_state_is_refused(machines: Machines) -> None:
    third = machines.third()
    (third / "local").mkdir()
    (third / "local" / "audit.jsonl").write_text("{}\n")
    push_from_third(machines)
    with pytest.raises(ConflictError, match="local/"):
        sync.run(machines.a)
    assert not (machines.a.root / "local" / "audit.jsonl").exists()


def test_a_remote_that_is_not_a_workspace_is_refused(tmp_path: Path) -> None:
    bare = make_bare(tmp_path / "remote.git")
    other = make_repo(tmp_path / "other")
    run(other, "remote", "add", "origin", str(bare))
    run(other, "push", "-q", "origin", "main")
    project, ws = make_project(tmp_path / "mine")
    private.apply(ws, private.plan(ws), remote=str(bare))
    run(ws.root, "branch", "-M", "main")
    with pytest.raises(ConflictError, match="not a Keel workspace"):
        sync.run(ws)


def test_an_incoming_action_waits_for_approval_here(machines: Machines) -> None:
    folder = machines.b.root / "actions"
    folder.mkdir(exist_ok=True)
    (folder / "tidy.md").write_text("---\ntitle: Tidy\ndescription: x\ntier: read\n---\nbody\n")
    sync.run(machines.b)
    notes = sync.run(machines.a)
    assert any("tidy" in n and "wait for approval" in n for n in notes)


def test_nothing_to_do_is_said_plainly(machines: Machines) -> None:
    assert sync.run(machines.a) == ["already in step: nothing to save, bring in or send"]


def test_a_sync_without_a_push_keeps_what_it_saved_for_later(machines: Machines) -> None:
    add_todo(machines.a, "later")
    notes = sync.run(machines.a, push=False)
    assert not any("sent to" in n for n in notes)
    assert sync.status(machines.a).ahead == 1


def test_changes_are_described_by_collection() -> None:
    lines = [
        "A\tcollections/todos/items/a.json",
        "M\tcollections/todos/items/b.json",
        "M\tcollections/changelog/items/c.json",
        "D\tactions/old.md",
        "R100\tdocs/x.md\tdocs/y.md",
    ]
    assert sync.summarize(lines) == [
        "actions: 1 removed",
        "changelog: 1 changed",
        "docs: 1 changed",
        "todos: 1 added, 1 changed",
    ]


def test_the_doctor_already_failing_does_not_block_every_sync(machines: Machines) -> None:
    damage = machines.a.root / "collections" / "todos" / "items" / "old-damage.json"
    damage.parent.mkdir(parents=True, exist_ok=True)
    damage.write_text("{nope")
    add_todo(machines.b, "fine")
    sync.run(machines.b)
    sync.run(machines.a)  # a had an error before and still has the same one: not worse
    assert "fine" in todo_ids(machines.a)
