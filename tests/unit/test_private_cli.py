"""The terminal side of where the workspace lives: what a person types, and what an agent's shell cannot do."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.gitkit import git_identity, make_bare, make_project, make_repo, run

from keel import private, setup_guided, sync
from keel.cli import main
from keel.store import Workspace

pytestmark = pytest.mark.usefixtures("git_identity")
_ = git_identity


def terminal(monkeypatch: pytest.MonkeyPatch, *answers: str) -> Iterator[str]:
    """Pretend a person is at a terminal and types these lines."""
    typed = iter(answers)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda *_: next(typed))
    return typed


def agent_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    monkeypatch.setattr(
        "builtins.input", lambda *_: pytest.fail("an agent's shell must not be asked")
    )


def keel(ws: Workspace, *words: str) -> int:
    return main([*words, "--workspace", str(ws.root)])


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, Workspace]:
    return make_project(tmp_path)


def test_an_agents_shell_can_read_but_not_decide(
    project: tuple[Path, Workspace],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, ws = project
    agent_shell(monkeypatch)
    assert keel(ws, "private") == 2
    captured = capsys.readouterr()
    assert "nothing has been decided" in captured.out and "Hide from this project" in captured.out
    assert "a person decides" in captured.err
    for flags in (["--keep"], ["--remote", "https://example.com/n.git"], ["--only-keel"]):
        assert keel(ws, "private", *flags) == 2
    assert not (ws.root / ".git").exists() and private.choice_of(ws) is None


def test_a_person_keeps_the_workspace_out_with_a_typed_yes(
    project: tuple[Path, Workspace],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, ws = project
    terminal(monkeypatch, "2", "https://example.com/me/notes.git", "yes")
    assert keel(ws, "private") == 0
    assert run(folder, "status", "--porcelain") == ""
    assert run(ws.root, "remote", "get-url", "origin") == "https://example.com/me/notes.git"
    assert keel(ws, "private") == 0
    assert "in a repository of its own" in capsys.readouterr().out


def test_keeping_it_in_the_project_is_one_command(
    project: tuple[Path, Workspace], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, ws = project
    terminal(monkeypatch)
    assert keel(ws, "private", "--keep") == 0
    assert private.choice_of(ws) == private.PROJECT


def test_a_remote_given_on_the_command_line_still_needs_a_yes(
    project: tuple[Path, Workspace], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, ws = project
    terminal(monkeypatch, "no")
    assert keel(ws, "private", "--remote", "https://example.com/me/notes.git") == 1
    assert not (ws.root / ".git").exists()
    terminal(monkeypatch, "yes")
    assert keel(ws, "private", "--remote", "https://example.com/me/notes.git", "--only-keel") == 0
    assert run(ws.root, "remote", "get-url", "origin") == "https://example.com/me/notes.git"


def test_a_folder_that_is_not_a_repository_has_nothing_to_ask(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = Workspace.init(tmp_path / "plain" / ".keel", "Plain")
    assert keel(ws, "private") == 0
    assert "nothing to decide" in capsys.readouterr().out


def test_init_inside_a_repository_asks_at_a_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = make_repo(tmp_path / "app")
    terminal(monkeypatch, "1")
    assert main(["init", str(folder / ".keel")]) == 0
    assert private.choice_of(Workspace.open(folder / ".keel")) == private.PROJECT


def test_init_inside_a_repository_leaves_a_note_for_an_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = make_repo(tmp_path / "app")
    agent_shell(monkeypatch)
    assert main(["init", str(folder / ".keel")]) == 0
    out = capsys.readouterr().out
    assert "keel private" in out and "you decide" in out
    assert not (folder / ".keel" / ".git").exists()


def test_init_outside_a_repository_says_nothing_about_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    agent_shell(monkeypatch)
    assert main(["init", str(tmp_path / "plain" / ".keel")]) == 0
    assert "keel private" not in capsys.readouterr().out


def test_setup_lists_it_as_a_decision_nobody_makes_for_the_person(
    project: tuple[Path, Workspace], capsys: pytest.CaptureFixture[str]
) -> None:
    _, ws = project
    assert keel(ws, "setup", "--json") == 0
    steps = {s["id"]: s for s in json.loads(capsys.readouterr().out)["steps"]}
    assert steps["home"]["state"] == "decide" and "default" not in steps["home"]
    assert len(steps["home"]["options"]) == 2
    private.keep_in_project(ws)
    assert keel(ws, "setup", "--json") == 0
    steps = {s["id"]: s for s in json.loads(capsys.readouterr().out)["steps"]}
    assert steps["home"]["state"] == "done"


def test_guided_setup_asks_it_first(project: tuple[Path, Workspace]) -> None:
    _, ws = project
    asked: list[str] = []

    def ask(question: str) -> str:
        asked.append(question)
        return "1" if len(asked) == 1 else "n"

    setup_guided.run(ws, ask=ask, out=lambda _: None, interactive=True, add_telegram=lambda: 0)
    assert asked[0].startswith("1, 2 or")
    assert private.choice_of(ws) == private.PROJECT


def test_the_doctor_says_when_the_choice_is_not_carried_out(
    project: tuple[Path, Workspace], capsys: pytest.CaptureFixture[str]
) -> None:
    _, ws = project
    private.record_choice(ws, private.SEPARATE)
    keel(ws, "doctor", "--json")
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert any("keel private" in f["message"] for f in findings)


def test_save_works_from_an_agents_shell_because_it_sends_nothing(
    project: tuple[Path, Workspace],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, ws = project
    private.apply(ws, private.plan(ws))
    agent_shell(monkeypatch)
    assert keel(ws, "save") == 0
    assert "nothing to save" in capsys.readouterr().out
    (ws.root / "docs").mkdir(exist_ok=True)
    (ws.root / "docs" / "note.md").write_text("hello\n")
    assert keel(ws, "save", "-m", "a note") == 0
    assert "saved 1 file(s): a note" in capsys.readouterr().out


def test_sync_is_for_a_person_but_anyone_may_look(
    tmp_path: Path,
    project: tuple[Path, Workspace],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, ws = project
    bare = make_bare(tmp_path / "remote.git")
    private.apply(ws, private.plan(ws), remote=str(bare))
    agent_shell(monkeypatch)
    assert keel(ws, "sync", "--dry-run") == 0
    assert "The remote has no such branch yet" in capsys.readouterr().out
    assert keel(ws, "sync") == 2  # a push is a person's act
    assert run(bare, "branch", "--list") == ""
    terminal(monkeypatch, "no")
    assert keel(ws, "sync") == 1
    assert run(bare, "branch", "--list") == ""
    terminal(monkeypatch, "yes")
    assert keel(ws, "sync") == 0
    assert "main" in run(bare, "branch", "--list")


def test_sync_says_plainly_when_it_cannot(
    project: tuple[Path, Workspace], capsys: pytest.CaptureFixture[str]
) -> None:
    _, ws = project
    assert keel(ws, "sync", "--dry-run") == 1
    assert "not in a repository of its own" in capsys.readouterr().err


def test_clone_is_for_a_person_on_a_new_machine(
    tmp_path: Path,
    project: tuple[Path, Workspace],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, ws = project
    bare = make_bare(tmp_path / "remote.git")
    private.apply(ws, private.plan(ws), remote=str(bare))
    sync.run(ws)
    other = make_repo(tmp_path / "other" / "app")
    monkeypatch.chdir(other)
    agent_shell(monkeypatch)
    assert main(["private", "--clone", str(bare)]) == 2
    terminal(monkeypatch)
    assert main(["private", "--clone", str(bare)]) == 0
    assert "keel init-agent" in capsys.readouterr().out
    assert (other / ".keel" / "keel.config.json").is_file()
    assert run(other, "status", "--porcelain") == ""


def test_an_agent_that_creates_the_workspace_is_told_to_ask(tmp_path: Path) -> None:
    from keel.bootstrap import Bootstrap

    repo = make_repo(tmp_path / "app")
    box = Bootstrap(repo)
    box.call("init_workspace", {"preset": "tracker"})  # the preview
    made = box.call("init_workspace", {"preset": "tracker"})
    assert made["status"] == "created"
    assert (
        "ask the user" in made["where_it_lives"].lower()
        and "keel private" in made["where_it_lives"]
    )

    plain = tmp_path / "plain"
    plain.mkdir()
    other = Bootstrap(plain)
    other.call("init_workspace", {"preset": "tracker"})
    assert "where_it_lives" not in other.call("init_workspace", {"preset": "tracker"})
