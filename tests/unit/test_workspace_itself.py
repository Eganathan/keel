"""Items about the workspace itself (a hub with sub-projects) are not an untracked project."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.doctor import diagnose
from keel.presets import install_tracker
from keel.projects import check_project, project_problems
from keel.store import Workspace
from keel.tools import Toolbox


@pytest.fixture
def hub(tmp_path: Path) -> Workspace:
    folder = tmp_path / "My-Hub"
    (folder / "sites" / "blog").mkdir(parents=True)
    ws = Workspace.init(folder / ".keel", "Command Hub")
    install_tracker(ws)
    ws.set_projects("sites")
    return ws


def todo(ws: Workspace, item_id: str, project: str) -> None:
    ws.add_item(make_item(item_id, collection="todos", title=item_id, fields={"project": project}))


@pytest.mark.parametrize("name", ["workspace", "hub", "command-hub", "my-hub"])
def test_the_workspace_itself_can_be_named_four_ways_without_a_warning(
    hub: Workspace, name: str
) -> None:
    todo(hub, "about-the-hub", name)
    assert project_problems(hub) == []
    assert [f for f in diagnose(hub.root).to_document()["findings"] if f["code"] == "project"] == []


def test_a_name_that_is_neither_the_workspace_nor_a_project_is_still_flagged(
    hub: Workspace,
) -> None:
    todo(hub, "stray", "nowhere")
    assert any("nowhere" in line for line in project_problems(hub))


def test_the_workspace_itself_is_a_valid_project_to_filter_by(hub: Workspace) -> None:
    todo(hub, "about-the-hub", "hub")
    todo(hub, "about-blog", "blog")
    check_project(hub, "workspace")  # does not raise
    box = Toolbox(hub, client="cli")
    ids = [
        i["id"] for i in box.call("list_items", {"collection": "todos", "project": "hub"})["items"]
    ]
    assert ids == ["about-the-hub"]
