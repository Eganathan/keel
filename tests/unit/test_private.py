"""Where the workspace lives: kept in the project's repository, or in a repository of its own that the project hides.

Real git in temporary folders; a bare folder stands in for the remote, so nothing goes near a network."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_bare, make_project, make_repo, run

from keel import private
from keel.errors import ConflictError, ValidationError
from keel.store import Workspace

pytestmark = pytest.mark.usefixtures("git_identity")
_ = git_identity  # a fixture, used by name


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, Workspace]:
    return make_project(tmp_path)


def status(project: Path) -> str:
    return run(project, "status", "--porcelain", "--untracked-files=all")


def test_a_fresh_project_has_something_to_decide(project: tuple[Path, Workspace]) -> None:
    here = private.layout(project[1])
    assert (here.applies, here.own_repo, here.hidden, here.choice) == (True, False, False, None)
    assert not here.settled


def test_a_folder_that_is_not_a_repository_has_nothing_to_decide(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    ws = Workspace.init(folder / ".keel", "Plain")
    assert private.layout(ws).settled
    with pytest.raises(ValidationError, match="git repository"):
        private.plan(ws)


def test_a_workspace_that_is_the_project_folder_has_nothing_to_hide(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "hub", "Hub")
    assert private.layout(ws).settled
    with pytest.raises(ValidationError, match="project folder itself"):
        private.plan(ws)


def test_the_plan_hides_the_workspace_and_what_keel_generated(
    project: tuple[Path, Workspace],
) -> None:
    folder, ws = project
    (folder / ".mcp.json").write_text("{}")
    (folder / ".claude" / "skills" / "keel").mkdir(parents=True)
    (folder / ".claude" / "skills" / "keel" / "SKILL.md").write_text("x")
    (folder / "AGENTS.md").write_text("mine")
    run(folder, "add", "AGENTS.md")
    run(folder, "commit", "-q", "-m", "agents")
    the_plan = private.plan(ws)
    assert ".keel/" in the_plan.hide and ".mcp.json" in the_plan.hide
    assert ".claude/skills/keel/" in the_plan.hide
    assert [p for p, _ in the_plan.kept] == ["AGENTS.md"]  # the project already tracks it
    assert the_plan.make_repo and the_plan.untrack == ()


def test_only_the_workspace_when_asked(project: tuple[Path, Workspace]) -> None:
    folder, ws = project
    (folder / ".mcp.json").write_text("{}")
    assert private.plan(ws, agent_files=False).hide == (".keel/",)


def test_apply_keeps_the_workspace_out_of_the_project_and_in_a_repository_of_its_own(
    project: tuple[Path, Workspace],
) -> None:
    folder, ws = project
    (folder / ".mcp.json").write_text("{}")
    assert ".keel/" in status(folder)
    private.apply(ws, private.plan(ws))
    assert status(folder) == ""  # nothing of Keel's is left for `git add -A`
    assert not (folder / ".gitignore").exists()  # the project's own ignore file is not touched
    assert run(ws.root, "log", "--format=%s") == private.MESSAGE
    assert run(ws.root, "ls-files", "--", "local") == ""  # local/ is never in it
    assert private.layout(ws).settled and private.choice_of(ws) == private.SEPARATE


def test_applying_twice_leaves_one_block_and_every_other_line(
    project: tuple[Path, Workspace],
) -> None:
    folder, ws = project
    exclude = Path(run(folder, "rev-parse", "--absolute-git-dir")) / "info" / "exclude"
    exclude.write_text("# mine\n*.swp\n")
    private.apply(ws, private.plan(ws))
    private.apply(ws, private.plan(ws))
    text = exclude.read_text()
    assert text.count(private.BEGIN) == 1 and text.count(private.END) == 1
    assert text.startswith("# mine\n*.swp\n")


def test_a_project_inside_a_bigger_repository_is_hidden_by_its_own_path(
    tmp_path: Path,
) -> None:
    hub = tmp_path / "hub"
    hub.mkdir()
    run(hub, "init", "-q", "-b", "main")
    inner = hub / "sub" / "app"
    inner.mkdir(parents=True)
    ws = Workspace.init(inner / ".keel", "App")
    private.apply(ws, private.plan(ws))
    exclude = Path(run(hub, "rev-parse", "--absolute-git-dir")) / "info" / "exclude"
    assert "/sub/app/.keel/" in exclude.read_text()
    assert ".keel" not in status(hub)


def test_files_the_project_already_committed_are_untracked_only_when_asked(
    project: tuple[Path, Workspace],
) -> None:
    folder, ws = project
    run(folder, "add", "-f", ".keel")
    run(folder, "commit", "-q", "-m", "keel in the repo")
    the_plan = private.plan(ws)
    assert the_plan.untrack and ".keel/keel.config.json" in the_plan.untrack
    private.apply(ws, the_plan)  # not asked: nothing is untracked
    assert private.layout(ws).tracked
    assert private.problems(ws)  # and the doctor says so
    private.apply(ws, private.plan(ws), untrack=True)
    assert private.layout(ws).tracked == ()
    assert "D  .keel/keel.config.json" in status(
        folder
    )  # staged for the person to commit, not committed
    assert "keel.config.json" in run(folder, "show", "HEAD", "--stat")  # history keeps it
    assert private.problems(ws) == []


def test_a_remote_is_added_and_replaced_without_sending_anything(
    project: tuple[Path, Workspace], tmp_path: Path
) -> None:
    folder, ws = project
    bare = make_bare(tmp_path / "remote.git")
    private.apply(ws, private.plan(ws), remote=str(bare))
    assert run(ws.root, "remote", "get-url", "origin") == str(bare)
    assert run(bare, "branch", "--list") == ""  # nothing was pushed
    private.apply(ws, private.plan(ws), remote="https://example.com/me/notes.git")
    assert run(ws.root, "remote", "get-url", "origin") == "https://example.com/me/notes.git"


@pytest.mark.parametrize("bad", ["-oProtocol=x", "ext::sh -c id", "https://x/a\nb"])
def test_a_remote_that_could_run_something_is_refused(
    project: tuple[Path, Workspace], bad: str
) -> None:
    _, ws = project
    with pytest.raises(ValidationError):
        private.apply(ws, private.plan(ws), remote=bad)


def test_git_hooks_do_not_run(project: tuple[Path, Workspace], tmp_path: Path) -> None:
    folder, ws = project
    marker = tmp_path / "hook-ran"
    hook = folder / ".keel" / ".git" / "hooks" / "pre-commit"
    private.apply(ws, private.plan(ws))
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    (ws.root / "note.txt").write_text("x")
    private.git(ws.root, "add", "-A", check=True)
    private.git(ws.root, "commit", "-q", "-m", "x", check=True)
    assert not marker.exists()


def test_keeping_it_in_the_repository_is_remembered(project: tuple[Path, Workspace]) -> None:
    _, ws = project
    private.keep_in_project(ws)
    assert private.layout(ws).settled and private.choice_of(ws) == private.PROJECT


def test_it_cannot_be_kept_in_once_it_has_a_repository_of_its_own(
    project: tuple[Path, Workspace],
) -> None:
    _, ws = project
    private.apply(ws, private.plan(ws))
    with pytest.raises(ConflictError, match="repository of its own"):
        private.keep_in_project(ws)


def test_a_new_machine_clones_the_workspace_and_hides_it(
    project: tuple[Path, Workspace], tmp_path: Path
) -> None:
    folder, ws = project
    bare = make_bare(tmp_path / "remote.git")
    private.apply(ws, private.plan(ws), remote=str(bare))
    run(ws.root, "push", "-q", "origin", "main")

    other, _ = make_project(tmp_path / "second", "app")
    for path in (other / ".keel").iterdir():  # a new machine has no workspace yet
        if path.is_dir():
            import shutil

            shutil.rmtree(path)
        else:
            path.unlink()
    (other / ".keel").rmdir()
    notes = private.clone(other, str(bare))
    assert any("keel init-agent" in n for n in notes)
    cloned = Workspace.open(other / ".keel")
    assert cloned.config["name"] == "App"
    assert status(other) == ""
    assert private.choice_of(cloned) == private.SEPARATE and private.layout(cloned).settled


def test_clone_refuses_a_folder_that_is_in_use(
    project: tuple[Path, Workspace], tmp_path: Path
) -> None:
    folder, _ = project
    with pytest.raises(ConflictError, match="not empty"):
        private.clone(folder, str(tmp_path / "nowhere.git"))


def test_clone_says_so_when_the_repository_is_not_a_workspace(tmp_path: Path) -> None:
    other = make_repo(tmp_path / "other")
    bare = tmp_path / "notes.git"
    source = tmp_path / "notes"
    source.mkdir()
    run(source, "init", "-q", "-b", "main")
    (source / "readme.txt").write_text("not keel")
    run(source, "add", ".")
    run(source, "commit", "-q", "-m", "x")
    run(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    with pytest.raises(ConflictError, match="not a Keel workspace"):
        private.clone(other, str(bare))
    assert (other / ".keel" / "readme.txt").exists()  # nothing is deleted


def test_the_question_changes_nothing_without_a_yes(project: tuple[Path, Workspace]) -> None:
    folder, ws = project
    answers = iter(["2", "", "no"])
    said: list[str] = []
    assert private.ask_home(ws, ask=lambda _: next(answers), out=said.append) is None
    assert not (ws.root / ".git").exists() and private.choice_of(ws) is None
    assert any("nothing was changed" in s for s in said)


def test_the_question_can_be_put_off(project: tuple[Path, Workspace]) -> None:
    _, ws = project
    assert private.ask_home(ws, ask=lambda _: "n", out=lambda _: None) is None
    assert private.choice_of(ws) is None  # still undecided: setup keeps it on its list


def test_the_question_keeps_it_in_the_repository(project: tuple[Path, Workspace]) -> None:
    _, ws = project
    assert private.ask_home(ws, ask=lambda _: "1", out=lambda _: None) == private.PROJECT
    assert (
        private.ask_home(ws, ask=lambda _: pytest.fail("asked twice"), out=lambda _: None)
        == private.PROJECT
    )


def test_the_question_hides_it_after_a_yes(project: tuple[Path, Workspace], tmp_path: Path) -> None:
    folder, ws = project
    answers = iter(["2", "", "yes"])
    assert private.ask_home(ws, ask=lambda _: next(answers), out=lambda _: None) == private.SEPARATE
    assert status(folder) == "" and (ws.root / ".git").exists()


def test_the_doctor_notices_a_choice_that_is_not_carried_out(
    project: tuple[Path, Workspace],
) -> None:
    _, ws = project
    private.record_choice(ws, private.SEPARATE)
    assert "run keel private" in private.problems(ws)[0]
    private.apply(ws, private.plan(ws))
    assert private.problems(ws) == []
