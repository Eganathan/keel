"""Onboarding: find projects, keep their docs honest against git, and say when work is pending."""

from __future__ import annotations

import datetime
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.discover import discover, normalize_remote
from keel.freshness import stale_docs
from keel.model import Collection, FieldDef, FieldValue
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def commit(folder: Path, name: str, content: str = "x") -> str:
    target = folder / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", f"change {name}")
    return git(folder, "rev-parse", "--short", "HEAD")


@pytest.fixture
def hub(tmp_path: Path) -> Workspace:
    root = tmp_path / "hub"
    android = root / "android"
    android.mkdir(parents=True)
    git(android, "init", "-q", "-b", "main")
    (android / "README.md").write_text("# Android\n\nThe Android client.\n", encoding="utf-8")
    commit(android, "build.gradle")
    (root / "blog").mkdir()
    (root / "blog" / "package.json").write_text("{}", encoding="utf-8")
    (root / "tools").mkdir()
    (root / "tools" / "notes.txt").write_text("not a project", encoding="utf-8")
    (root / "node_modules" / "dep").mkdir(parents=True)
    (root / "node_modules" / "dep" / "package.json").write_text("{}", encoding="utf-8")
    (root / "sites" / "landing").mkdir(parents=True)
    git(root / "sites" / "landing", "init", "-q", "-b", "main")
    (android / "app").mkdir()
    (android / "app" / "build.gradle").write_text("", encoding="utf-8")
    ws = Workspace.init(root / ".keel", "Hub")
    install_tracker(ws)
    return ws


# -- discover -----------------------------------------------------------------------------------------------


def test_discover_finds_project_folders_and_skips_the_rest(hub: Workspace) -> None:
    found = {c.path: c for c in discover(hub)}
    assert set(found) == {"android", "blog", "sites/landing"}
    assert "android" in found["android"].stack and found["android"].branch == "main"
    assert "node" in found["blog"].stack and found["blog"].branch is None
    assert found["android"].description.startswith("The Android client")
    assert found["sites/landing"].id == "landing"


def test_discover_marks_registered_folders(hub: Workspace) -> None:
    hub.add_item(make_item("android", collection="projects", title="Android", fields={}))
    hub.update_item(replace(hub.get_item("projects", "android"), path="android/"))
    registered = {c.path: c.registered for c in discover(hub)}
    assert registered == {"android": True, "blog": False, "sites/landing": False}


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("https://example.com/org/repo.git", "https://example.com/org/repo"),
        ("git@example.com:org/repo.git", "https://example.com/org/repo"),
        ("ssh://git@example.com/org/repo.git", "https://example.com/org/repo"),
        ("https://user:pw-" + "value@example.com/org/repo", "https://example.com/org/repo"),
        ("/local/path/repo", None),
        ("", None),
    ],
)
def test_remote_urls_are_normalised_without_credentials(remote: str, expected: str | None) -> None:
    result = normalize_remote(remote)
    assert result == expected
    assert result is None or "pw-" not in result


def test_discover_command_is_a_dry_run_until_apply(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(hub.root.parent)
    assert main(["discover"]) == 0
    assert "3 to create" in capsys.readouterr().out
    assert hub.list_items("projects") == []
    assert main(["discover", "--apply"]) == 0
    assert {i.id for i in hub.list_items("projects")} == {"android", "blog", "landing"}
    assert hub.get_item("projects", "landing").path == "sites/landing"
    assert main(["discover", "--apply"]) == 0  # nothing new the second time
    assert "0 to create" in capsys.readouterr().out
    assert main(["doctor", "--strict"]) == 0


def test_the_discover_tool_is_read_only(hub: Workspace) -> None:
    box = Toolbox(hub, read_only=True)
    result = box.call("discover")
    assert {c["path"] for c in result["candidates"]} == {"android", "blog", "sites/landing"}
    assert hub.list_items("projects") == []


# -- upgrading an existing workspace -----------------------------------------------------------------------


def test_the_preset_adds_missing_fields_to_an_existing_collection(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "Old")
    ws.create_collection(
        Collection("docs", "Docs", "Old docs.", view="links", fields=(FieldDef("note", "text"),))
    )
    install_tracker(ws)
    names = [f.name for f in ws.get_collection("docs").fields]
    assert names[0] == "note"
    assert {"project", "kind", "watches", "verified_commit"} <= set(names)
    install_tracker(ws)  # repeatable
    assert [f.name for f in ws.get_collection("docs").fields] == names


# -- freshness ----------------------------------------------------------------------------------------------


def register_android(ws: Workspace) -> str:
    ws.add_item(make_item("android", collection="projects", title="Android", fields={}))
    ws.update_item(replace(ws.get_item("projects", "android"), path="android"))
    return commit(ws.root.parent / "android", "src/main.kt")


def add_doc(ws: Workspace, sha: str | None, watches: list[str] | None = None) -> None:
    fields: dict[str, FieldValue] = {"project": "android", "watches": watches or ["src"]}
    if sha:
        fields["verified_commit"] = sha
    ws.add_item(
        make_item("android-architecture", collection="docs", title="Android", fields=fields)
    )


def test_a_doc_is_stale_when_watched_paths_changed_since_it_was_verified(hub: Workspace) -> None:
    sha = register_android(hub)
    add_doc(hub, sha)
    assert stale_docs(hub) == []
    commit(hub.root.parent / "android", "docs/other.md")  # not a watched path
    assert stale_docs(hub) == []
    commit(hub.root.parent / "android", "src/main.kt", "changed")
    [stale] = stale_docs(hub)
    assert stale.id == "android-architecture" and stale.commits == 1 and stale.project == "android"


def test_a_doc_never_verified_or_with_an_unknown_commit_is_stale(hub: Workspace) -> None:
    register_android(hub)
    add_doc(hub, None)
    assert "never verified" in stale_docs(hub)[0].reason
    hub.update_item(
        replace(
            hub.get_item("docs", "android-architecture"),
            fields={"project": "android", "watches": ["src"], "verified_commit": "0123abc"},
        )
    )
    assert "not found" in stale_docs(hub)[0].reason


def test_docs_without_watches_are_never_stale(hub: Workspace) -> None:
    register_android(hub)
    hub.add_item(
        make_item("plain", collection="docs", title="Plain", fields={"project": "android"})
    )
    assert stale_docs(hub) == []


def test_mark_verified_records_the_head_and_the_date(hub: Workspace) -> None:
    register_android(hub)
    add_doc(hub, None)
    result = Toolbox(hub).call(
        "mark_verified", {"collection": "docs", "id": "android-architecture"}
    )
    head = git(hub.root.parent / "android", "rev-parse", "--short", "HEAD")
    assert result["fields"]["verified_commit"] == head
    assert result["last_verified"] == datetime.date.today().isoformat()
    assert stale_docs(hub) == []
    assert "mark_verified" not in {t.name for t in Toolbox(hub, read_only=True).tools()}


def test_mark_verified_refuses_a_doc_without_a_git_project(hub: Workspace) -> None:
    hub.add_item(make_item("orphan", collection="docs", title="Orphan", fields={}))
    with pytest.raises(ToolError) as caught:
        Toolbox(hub).call("mark_verified", {"collection": "docs", "id": "orphan"})
    assert "project" in str(caught.value)


# -- the briefing says what is pending ----------------------------------------------------------------------


def test_the_briefing_lists_pending_onboarding(hub: Workspace) -> None:
    sha = register_android(hub)
    add_doc(hub, sha)
    commit(hub.root.parent / "android", "src/main.kt", "changed again")
    result = Toolbox(hub).call("briefing", {"all_projects": True})
    pending = result["onboarding"]
    assert {u["path"] for u in pending["unregistered"]} == {"blog", "sites/landing"}
    assert pending["stale_docs"][0]["id"] == "android-architecture"


def test_a_project_without_docs_is_not_something_waiting(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Docs get written as work teaches something; their absence is not a chore. `keel docs` still lists it."""
    register_android(hub)
    pending = Toolbox(hub).call("briefing", {"all_projects": True})["onboarding"]
    assert "projects_without_docs" not in pending
    monkeypatch.chdir(hub.root.parent)
    assert main(["docs"]) == 0
    assert "android: no docs yet" in capsys.readouterr().out


def test_nothing_pending_means_no_onboarding_section(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "p" / ".keel", "Quiet")
    install_tracker(ws)
    assert "onboarding" not in Toolbox(ws).call("briefing", {"all_projects": True})


def test_the_session_hook_text_asks_the_agent_to_offer_onboarding(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(hub.root.parent)
    assert main(["briefing", "--hook"]) == 0
    text = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Onboarding" in text and "keel-onboard" in text and "blog" in text


def test_mark_verified_works_from_the_command_line(
    hub: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    register_android(hub)
    add_doc(hub, None)
    monkeypatch.chdir(hub.root.parent)
    assert main(["mark-verified", "docs", "android-architecture"]) == 0
    head = git(hub.root.parent / "android", "rev-parse", "--short", "HEAD")
    assert hub.get_item("docs", "android-architecture").fields["verified_commit"] == head
    assert head in capsys.readouterr().out and stale_docs(hub) == []
