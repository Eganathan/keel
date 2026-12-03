"""The hub model: one workspace at the command-center folder, project folders beneath it."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.errors import NotFoundError
from keel.model import Collection, FieldDef, FieldValue
from keel.presets import install_tracker
from keel.projects import project_of_folder
from keel.search import search
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def hub(tmp_path: Path) -> Workspace:
    root = tmp_path / "hub"
    for folder in ("android/app/src", "sites/blog", "android-extra"):
        (root / folder).mkdir(parents=True)
    (root / "android" / "README.md").write_text("# Android", encoding="utf-8")
    ws = Workspace.init(root / ".keel", "Command center")
    install_tracker(ws)
    ws.create_collection(
        Collection(
            "accounts", "Accounts", "Sensitive.", sensitive=True, fields=(FieldDef("e", "text"),)
        )
    )
    ws.add_item(make_item("android", collection="projects", title="Android app", fields={}))
    ws.add_item(make_item("blog", collection="projects", title="Blog", fields={}))
    for item_id, path in (("android", "android"), ("blog", "sites/blog")):
        stored = ws.get_item("projects", item_id)
        ws.update_item(replace(stored, path=path))

    def todo(item_id: str, project: str | None, state: str | None = None) -> None:
        fields: dict[str, FieldValue] = {"project": project} if project else {}
        ws.add_item(make_item(item_id, collection="todos", title=f"Todo {item_id}", fields=fields))
        if state:
            ws.move("todos", item_id, state)

    todo("t1", "android")
    todo("t2", "android", "in-progress")
    todo("t3", "blog")
    todo("t4", None)
    ws.add_item(make_item("readme", collection="docs", title="Android readme", fields={}, url=None))
    ws.update_item(replace(ws.get_item("docs", "readme"), path="android/README.md"))
    ws.add_item(make_item("acct", collection="accounts", title="Secret account", fields={"e": "x"}))
    return ws


def test_a_folder_belongs_to_the_project_whose_path_contains_it(hub: Workspace) -> None:
    base = hub.root.parent
    assert project_of_folder(hub, base / "android" / "app" / "src") == "android"
    assert project_of_folder(hub, base / "android") == "android"
    assert project_of_folder(hub, base / "sites" / "blog") == "blog"
    assert project_of_folder(hub, base) is None
    assert project_of_folder(hub, base / "android-extra") is None  # not a prefix match
    assert project_of_folder(hub, base.parent) is None


def test_no_projects_collection_means_no_project(workspace: Workspace) -> None:
    assert project_of_folder(workspace, workspace.root) is None


def test_list_items_can_be_limited_to_a_project(hub: Workspace) -> None:
    box = Toolbox(hub)
    todos = box.call("list_items", {"collection": "todos", "project": "android"})
    assert {i["id"] for i in todos["items"]} == {"t1", "t2"}
    docs = box.call("list_items", {"collection": "docs", "project": "android"})
    assert [i["id"] for i in docs["items"]] == ["readme"]  # belongs by path
    assert box.call("list_items", {"collection": "docs", "project": "blog"})["items"] == []


def test_search_can_be_limited_to_a_project(hub: Workspace) -> None:
    everything = {h.id for h in search(hub, "todo")}
    assert everything == {"t1", "t2", "t3", "t4"}
    assert {h.id for h in search(hub, "todo", project="blog")} == {"t3"}
    result = Toolbox(hub).call("search", {"query": "todo", "project": "android"})
    assert {h["id"] for h in result["hits"]} == {"t1", "t2"}


def test_an_unknown_project_is_refused_with_the_known_ones(hub: Workspace) -> None:
    with pytest.raises(ToolError) as caught:
        Toolbox(hub).call("list_items", {"collection": "todos", "project": "ghost"})
    assert "android" in str(caught.value) and "blog" in str(caught.value)
    with pytest.raises(NotFoundError):
        search(hub, "todo", project="ghost")


def todos_in(briefing: dict, collection: str = "todos") -> dict:  # type: ignore[type-arg]
    return next(c for c in briefing["collections"] if c["collection"] == collection)


def test_briefing_for_a_project(hub: Workspace) -> None:
    result = Toolbox(hub).call("briefing", {"project": "android"})
    assert result["scope"] == {"project": "android", "inferred": False}
    todos = todos_in(result)
    states = {s["state"]: s for s in todos["states"]}
    assert [i["id"] for i in states["in-progress"]["items"]] == ["t2"]
    assert states["in-progress"]["kind"] == "in-flight"
    assert states["open"]["count"] == 1 and states["open"]["kind"] == "open"
    assert todos["unassigned"] == 1  # t4 has no project
    summary = {p["project"]: p for p in result["projects"]}
    assert summary["android"] == {"project": "android", "in_flight": 1, "open": 1}
    assert summary["blog"] == {"project": "blog", "in_flight": 0, "open": 1}
    assert result["health"] == {"errors": 0, "warnings": 0}


def test_briefing_for_the_whole_hub(hub: Workspace) -> None:
    result = Toolbox(hub).call("briefing", {"all_projects": True})
    assert result["scope"] == {"project": None, "inferred": False}
    states = {s["state"]: s for s in todos_in(result)["states"]}
    assert states["open"]["count"] == 3
    summary = {p["project"]: p for p in result["projects"]}
    assert set(summary) == {"android", "blog"}  # the hub view still shows each project's state


def test_briefing_infers_the_project_from_the_current_folder(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(hub.root.parent / "sites" / "blog")
    result = Toolbox(hub).call("briefing")
    assert result["scope"] == {"project": "blog", "inferred": True}
    monkeypatch.chdir(hub.root.parent)
    assert Toolbox(hub).call("briefing")["scope"] == {"project": None, "inferred": False}


def test_briefing_names_no_items_of_a_sensitive_collection(hub: Workspace) -> None:
    result = Toolbox(hub).call("briefing", {"all_projects": True})
    assert "accounts" not in {c["collection"] for c in result["collections"]}  # no workflow anyway
    assert "Secret account" not in json.dumps(result)


def test_briefing_is_a_read_tool(hub: Workspace) -> None:
    box = Toolbox(hub, read_only=True)
    assert "briefing" in {t.name for t in box.tools()}
    box.call("briefing", {"all_projects": True})
    assert not (hub.root / "local" / "audit.jsonl").exists()


def test_cli_briefing_prints_the_scope_and_the_work(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(hub.root.parent / "android" / "app")
    assert main(["briefing"]) == 0
    out = capsys.readouterr().out
    assert "project android" in out and "Todo t2" in out and "blog" in out
    assert main(["briefing", "--all"]) == 0
    assert "all projects" in capsys.readouterr().out


def test_cli_list_and_search_take_a_project(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(hub.root.parent)
    assert main(["list", "todos", "--project", "blog"]) == 0
    out = capsys.readouterr().out
    assert "t3" in out and "t1" not in out
    assert main(["search", "todo", "--project", "blog"]) == 0
    assert "t3" in capsys.readouterr().out


def test_briefing_shows_the_git_state_of_a_project_folder(hub: Workspace) -> None:
    import subprocess

    folder = hub.root.parent / "android"
    git = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "first"], check=True)
    (folder / "new.txt").write_text("x", encoding="utf-8")
    result = Toolbox(hub).call("briefing", {"all_projects": True})
    summary = {p["project"]: p for p in result["projects"]}
    assert summary["android"]["git"] == {"branch": "main", "uncommitted": 1}
    assert "git" not in summary["blog"]  # not a repository
