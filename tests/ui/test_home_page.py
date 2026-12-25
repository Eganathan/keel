"""The Setup page's "where the workspace lives" and "save and sync": the same decisions as the terminal, by click."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_bare, make_project, make_repo, run
from tests.ui.test_server import Client, serve

from keel import private, sync
from keel.store import Workspace
from keel.tools import Toolbox

pytestmark = pytest.mark.usefixtures("git_identity")
_ = git_identity


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return make_project(tmp_path)[0]


@pytest.fixture
def live(project: Path) -> Iterator[Client]:
    yield from serve(project / ".keel", project)


def test_the_page_is_told_whether_the_folder_is_a_repository(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    repo = make_repo(tmp_path / "repo")
    for folder, expected in ((plain, False), (repo, True)):
        client = next(serve(folder / ".keel", folder))
        assert client.get("/api/state")[1]["in_git"] is expected


def test_the_choice_is_offered_with_what_it_would_do(live: Client) -> None:
    status, home = live.get("/api/setup/home")
    assert status == 200 and home["applies"] and not home["settled"] and home["choice"] is None
    assert home["plan"]["hide"][0] == ".keel/" and home["sync"] is None
    assert any("Hide from this project" in line for line in home["plan"]["lines"])
    only = live.get("/api/setup/home?agent_files=0")[1]["plan"]["hide"]
    assert only == [".keel/"]


def test_keeping_it_in_the_repository_is_remembered(live: Client) -> None:
    assert live.post("/api/setup/home", {"choice": "project"})[0] == 200
    assert live.get("/api/setup/home")[1]["settled"] is True
    checklist = live.get("/api/setup/checklist")[1]["steps"]
    assert next(s for s in checklist if s["id"] == "home")["state"] == "done"


def test_keeping_it_out_hides_it_and_sets_the_remote(live: Client, project: Path) -> None:
    body = {"choice": "separate", "remote": "https://example.com/me/notes.git"}
    status, result = live.post("/api/setup/home", body)
    assert status == 200 and any("hid" in n for n in result["notes"])
    assert run(project, "status", "--porcelain") == ""
    home = live.get("/api/setup/home")[1]
    assert home["own_repo"] and home["hidden"] and home["settled"] and home["plan"] is None
    assert home["remote"] == "https://example.com/me/notes.git"
    assert home["sync"]["problem"] is None


def test_files_the_project_commits_are_untracked_only_when_ticked(
    live: Client, project: Path
) -> None:
    run(project, "add", "-f", ".keel")
    run(project, "commit", "-q", "-m", "keel in the repo")
    assert live.get("/api/setup/home")[1]["plan"]["untrack"] > 0
    live.post("/api/setup/home", {"choice": "separate"})
    assert live.get("/api/setup/home")[1]["tracked"] > 0
    live.post("/api/setup/home", {"choice": "separate", "untrack": True})
    assert live.get("/api/setup/home")[1]["tracked"] == 0


def test_a_bad_choice_or_remote_is_refused_and_changes_nothing(live: Client, project: Path) -> None:
    assert live.post("/api/setup/home", {"choice": "whatever"})[0] == 400
    assert live.post("/api/setup/home", {"choice": "separate", "remote": "-oProtocol=x"})[0] == 400
    assert not (project / ".keel" / ".git").exists()


def test_the_choice_is_written_to_the_audit_log(live: Client, project: Path) -> None:
    live.post("/api/setup/home", {"choice": "project"})
    log = (project / ".keel" / "local" / "audit.jsonl").read_text()
    assert "workspace_home" in log and "ui" in log


def test_save_preview_and_sync_by_click(live: Client, project: Path, tmp_path: Path) -> None:
    bare = make_bare(tmp_path / "remote.git")
    live.post("/api/setup/home", {"choice": "separate", "remote": str(bare)})
    status, seen = live.get("/api/sync/preview")
    assert status == 200 and any("no such branch yet" in line for line in seen["lines"])
    assert run(bare, "branch", "--list") == ""  # looking sent nothing
    status, result = live.post("/api/sync/run", {})
    assert status == 200 and any("sent to" in n for n in result["notes"])
    assert "main" in run(bare, "branch", "--list")
    (project / ".keel" / "docs").mkdir(exist_ok=True)
    (project / ".keel" / "docs" / "n.md").write_text("hello\n")
    saved = live.post("/api/sync/save", {"message": "a note"})[1]
    assert saved == {"committed": True, "message": "a note", "files": 1}
    assert live.post("/api/sync/save", {})[1]["committed"] is False
    assert "workspace_sync" in (project / ".keel" / "local" / "audit.jsonl").read_text()


def test_a_conflict_comes_back_as_words_and_changes_nothing(
    live: Client, project: Path, tmp_path: Path
) -> None:
    bare = make_bare(tmp_path / "remote.git")
    live.post("/api/setup/home", {"choice": "separate", "remote": str(bare)})
    live.post("/api/sync/run", {})
    third = tmp_path / "third"
    run(tmp_path, "clone", "-q", str(bare), str(third))
    (third / "docs").mkdir()
    (third / "docs" / "x.md").write_text("from the other machine\n")
    run(third, "add", "-A")
    run(third, "commit", "-q", "-m", "other")
    run(third, "push", "-q", "origin", "main")
    status, seen = live.get("/api/sync/preview")
    assert status == 200 and seen["incoming"] == ["docs: 1 added"]


def test_sync_says_why_when_the_workspace_has_no_repository_of_its_own(live: Client) -> None:
    status, body = live.get("/api/sync/preview")
    assert status == 409 and "not in a repository of its own" in str(body)
    assert live.post("/api/sync/save", {})[0] == 409


def test_creating_a_workspace_can_include_the_choice(tmp_path: Path) -> None:
    folder = make_repo(tmp_path / "app")
    client = next(serve(folder / ".keel", folder))
    status, result = client.post("/api/setup/init", {"name": "App", "home": "separate"})
    assert status == 200 and any("hid" in n for n in result["home"])
    assert run(folder, "status", "--porcelain") == ""


def test_a_problem_with_the_choice_never_loses_the_new_workspace(tmp_path: Path) -> None:
    folder = make_repo(tmp_path / "app")
    client = next(serve(folder / ".keel", folder))
    status, result = client.post(
        "/api/setup/init", {"name": "App", "home": "separate", "remote": "-bad"}
    )
    assert status == 200 and "home_error" in result
    assert (folder / ".keel" / "keel.config.json").is_file()


def test_a_new_machine_clones_before_there_is_a_workspace(tmp_path: Path) -> None:
    folder, ws = make_project(tmp_path / "first")
    bare = make_bare(tmp_path / "remote.git")
    private.apply(ws, private.plan(ws), remote=str(bare))
    sync.run(ws)
    second = make_repo(tmp_path / "second" / "app")
    client = next(serve(second / ".keel", second))
    assert client.post("/api/setup/home/clone", {})[0] == 400
    status, result = client.post("/api/setup/home/clone", {"url": str(bare)})
    assert status == 200 and any("keel init-agent" in n for n in result["notes"])
    assert Workspace.open(second / ".keel").config["name"] == "App"
    assert run(second, "status", "--porcelain") == ""
    assert client.post("/api/setup/home/clone", {"url": str(bare)})[0] == 409  # now it exists


def test_none_of_this_is_a_tool_an_agent_can_call(project: Path) -> None:
    names = {t.name for t in Toolbox(Workspace.open(project / ".keel"), client="mcp").tools()}
    assert not {n for n in names if "sync" in n or "private" in n or "home" in n}


def test_home_greets_the_owner_by_the_name_git_knows(live: Client, project: Path) -> None:
    run(project, "config", "user.name", "Asha Rao")
    assert live.get("/api/today")[1]["name"] == "Asha"
