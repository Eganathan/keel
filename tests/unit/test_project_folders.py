from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.discover import discover, track, untrack
from keel.doctor import diagnose
from keel.errors import NotFoundError, ValidationError
from keel.presets import install_tracker
from keel.projects import check_project, folder_candidates, project_ids, project_paths
from keel.store import Workspace
from keel.tools import Toolbox


def _add(box: Toolbox, item_id: str, project: str) -> None:
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": item_id,
            "title": item_id,
            "description": "d",
            "fields": {"project": project},
        },
    )


@pytest.fixture
def hub(tmp_path: Path) -> Workspace:
    """A hub folder with a `projects/` folder of plain project folders (no build files, no git). Folders are
    suggested, not tracked: a person chooses."""
    for name in ("android", "ios", "server", ".cache", "node_modules", "docs"):
        (tmp_path / "projects" / name).mkdir(parents=True)
    workspace = Workspace.init(tmp_path / ".keel", "Hub")
    install_tracker(workspace)
    workspace.set_projects("projects", ignore=["docs"])
    return workspace


@pytest.fixture
def auto_hub(hub: Workspace) -> Workspace:
    hub.set_projects("projects", auto=True)
    return hub


def test_folders_are_suggested_not_tracked_until_chosen(hub: Workspace) -> None:
    found = {c.id: c for c in discover(hub)}
    assert sorted(found) == [
        "android",
        "ios",
        "server",
    ]  # hidden, dependency and ignored folders are not
    assert found["android"].path == "projects/android" and not found["android"].registered
    assert project_ids(hub) == [] and project_paths(hub) == {}
    with pytest.raises(NotFoundError, match=r"keel projects --track android"):
        check_project(hub, "android")  # the message says how to track it

    assert track(hub, ["android", "ios"]) == ["android", "ios"]
    assert track(hub, ["android"]) == []  # already tracked
    assert project_ids(hub) == ["android", "ios"]
    assert project_paths(hub)["ios"] == "projects/ios"
    check_project(hub, "ios")
    with pytest.raises(NotFoundError, match="no folder to track as nope"):
        track(hub, ["server", "nope"])
    assert "server" not in project_ids(hub)  # nothing was registered by a failed call


def test_without_automatic_tracking_filing_work_does_not_register(hub: Workspace) -> None:
    _add(Toolbox(hub, client="cli"), "one", "android")
    assert hub.list_items("projects") == []


def test_automatic_tracking_counts_every_folder_and_registers_on_first_use(
    auto_hub: Workspace,
) -> None:
    assert project_ids(auto_hub) == ["android", "ios", "server"]
    (auto_hub.root.parent / "projects" / "web").mkdir()
    assert "web" in project_ids(auto_hub)  # a new folder needs no step
    check_project(auto_hub, "web")

    box = Toolbox(auto_hub, client="cli")
    _add(box, "one", "android")
    _add(box, "two", "android")
    assert [(i.id, i.path) for i in auto_hub.list_items("projects")] == [
        ("android", "projects/android")
    ]
    _add(box, "three", "ios")
    box.call("update_item", {"collection": "todos", "id": "three", "fields": {"project": "server"}})
    assert [i.id for i in auto_hub.list_items("projects")] == ["android", "ios", "server"]


def test_two_folders_that_make_the_same_id_both_survive(tmp_path: Path) -> None:
    for name in ("My App", "my-app"):
        (tmp_path / "projects" / name).mkdir(parents=True)
    ws = Workspace.init(tmp_path / ".keel", "Hub")
    install_tracker(ws)
    ws.set_projects("projects")
    found = folder_candidates(ws)
    assert sorted(found.values()) == ["projects/My App", "projects/my-app"]
    assert len(found) == 2


def test_a_registered_project_keeps_its_own_path(auto_hub: Workspace) -> None:
    item = make_item("android", collection="projects", title="Android", fields={})
    auto_hub.add_item(replace(item, path="elsewhere/droid"))
    assert project_paths(auto_hub)["android"] == "elsewhere/droid"
    assert project_ids(auto_hub).count("android") == 1


def test_untracking_removes_the_record_and_ignores_the_folder_but_keeps_the_work(
    hub: Workspace,
) -> None:
    track(hub, ["android"])
    _add(Toolbox(hub, client="cli"), "one", "android")
    untrack(hub, "android")
    assert hub.list_items("projects") == []
    assert "android" in hub.projects_ignore and "android" not in {c.id for c in discover(hub)}
    assert [i.id for i in hub.list_items("todos")] == ["one"]  # the work stays
    with pytest.raises(NotFoundError):
        untrack(hub, "android")


def test_the_doctor_warns_about_work_naming_an_untracked_project(hub: Workspace) -> None:
    box = Toolbox(hub, client="cli")
    _add(box, "one", "android")  # a found folder, not tracked
    _add(box, "two", "typo-project")  # no such folder
    messages = [f.message for f in diagnose(hub.root).findings if f.code == "project"]
    assert any("android" in m and "keel projects --track android" in m for m in messages)
    assert any("typo-project" in m and "no such project" in m for m in messages)
    track(hub, ["android"])
    messages = [f.message for f in diagnose(hub.root).findings if f.code == "project"]
    assert len(messages) == 1 and "typo-project" in messages[0]


def test_the_root_must_be_a_folder_inside_the_workspace_and_auto_needs_a_root(
    hub: Workspace,
) -> None:
    for bad in ("../outside", "/etc", "nope"):
        with pytest.raises(ValidationError):
            hub.set_projects(bad)
    hub.set_projects(None)
    assert hub.projects_root is None and not hub.projects_auto
    with pytest.raises(ValidationError, match="projects root"):
        hub.set_projects(None, auto=True)


def test_without_a_root_discovery_is_unchanged(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "package.json").write_text("{}")
    workspace = Workspace.init(tmp_path / ".keel", "Hub")
    install_tracker(workspace)
    assert [c.id for c in discover(workspace)] == ["app"]


def test_projects_command_chooses_what_is_tracked(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    where = ["--workspace", str(hub.root)]
    assert main(["projects", *where]) == 0
    out = capsys.readouterr().out
    assert "suggested" in out and "found" in out and "tracked" not in out.split("suggested")[1]

    assert main(["projects", *where, "--track", "android", "server"]) == 0
    out = capsys.readouterr().out
    assert out.count("tracked") >= 2 and "ios" in out
    assert [i.id for i in hub.list_items("projects")] == ["android", "server"]

    assert main(["projects", *where, "--untrack", "server", "--ignore", "docs,ios"]) == 0
    out = capsys.readouterr().out
    assert "server" not in out and "ios" not in out  # ignored folders are not listed

    assert main(["projects", *where, "--auto"]) == 0
    assert "tracked automatically" in capsys.readouterr().out
    assert main(["projects", *where, "--track", "nope"]) == 1  # a clear error, not a trace


def test_a_tracked_project_whose_folder_is_gone_says_so(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    track(hub, ["ios"])
    (hub.root.parent / "projects" / "ios").rmdir()
    assert main(["projects", "--workspace", str(hub.root)]) == 0
    assert "folder missing" in capsys.readouterr().out
