from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.discover import discover
from keel.errors import ValidationError
from keel.presets import install_tracker
from keel.projects import check_project, project_ids, project_paths
from keel.store import Workspace
from keel.tools import Toolbox


@pytest.fixture
def hub(tmp_path: Path) -> Workspace:
    """A hub folder with a `projects/` folder of plain project folders (no build files, no git)."""
    for name in ("android", "ios", "server", ".cache", "node_modules", "docs"):
        (tmp_path / "projects" / name).mkdir(parents=True)
    workspace = Workspace.init(tmp_path / ".keel", "Hub")
    install_tracker(workspace)
    workspace.set_projects("projects", ignore=["docs"])
    return workspace


def test_every_visible_folder_under_the_root_is_a_project(hub: Workspace) -> None:
    found = {c.id: c for c in discover(hub)}
    assert sorted(found) == [
        "android",
        "ios",
        "server",
    ]  # hidden, dependency and ignored folders are not
    assert found["android"].path == "projects/android"
    assert not found["android"].registered
    assert project_paths(hub)["ios"] == "projects/ios"
    assert project_ids(hub) == ["android", "ios", "server"]


def test_a_new_folder_appears_without_any_step(hub: Workspace) -> None:
    (hub.root.parent / "projects" / "web").mkdir()
    assert "web" in project_ids(hub)
    check_project(hub, "web")  # a filter on it is accepted


def test_the_first_item_for_a_folder_registers_it_once(hub: Workspace) -> None:
    box = Toolbox(hub, client="cli")
    for item_id in ("one", "two"):
        box.call(
            "add_item",
            {
                "collection": "todos",
                "id": item_id,
                "title": item_id,
                "description": "d",
                "fields": {"project": "android"},
            },
        )
    registered = hub.list_items("projects")
    assert [(i.id, i.path) for i in registered] == [("android", "projects/android")]
    assert any(c.registered for c in discover(hub) if c.id == "android")


def test_a_registered_project_keeps_its_own_path(hub: Workspace) -> None:
    item = make_item("android", collection="projects", title="Android", fields={})
    hub.add_item(replace(item, path="elsewhere/droid"))
    assert project_paths(hub)["android"] == "elsewhere/droid"
    assert project_ids(hub).count("android") == 1


def test_the_root_must_be_a_folder_inside_the_workspace(hub: Workspace) -> None:
    for bad in ("../outside", "/etc", "nope"):
        with pytest.raises(ValidationError):
            hub.set_projects(bad)


def test_without_a_root_discovery_is_unchanged(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "package.json").write_text("{}")
    workspace = Workspace.init(tmp_path / ".keel", "Hub")
    install_tracker(workspace)
    assert [c.id for c in discover(workspace)] == ["app"]


def test_projects_command_sets_the_root_and_lists_projects(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            ["projects", "--workspace", str(hub.root), "--root", "projects", "--ignore", "docs,ios"]
        )
        == 0
    )
    assert main(["projects", "--workspace", str(hub.root)]) == 0
    out = capsys.readouterr().out
    assert "android" in out and "server" in out and "ios" not in out
