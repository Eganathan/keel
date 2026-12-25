"""Which platform a project is, what its crew is given for it, and what waits for the owner's yes."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.gitkit import git_identity, run  # noqa: F401
from tests.unit.test_crew import Agent, quiet, says, ws  # noqa: F401

from keel import crew, platforms, skills
from keel.cli import main
from keel.store import Workspace


def files(folder: Path, **named: str) -> Path:
    for name, text in named.items():
        path = folder / name.replace("__", "/").replace("_DOT_", ".")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


COMPOSE = {"settings_DOT_gradle_DOT_kts": "", "gradlew": "",
           "gradle__libs_DOT_versions_DOT_toml": 'ui = "org.jetbrains.compose.ui:ui"'}  # fmt: skip


@pytest.mark.parametrize(
    ("named", "kind", "check"),
    [
        (COMPOSE, "cmp", "./gradlew jvmTest"),
        ({**COMPOSE, "shared__build_DOT_gradle_DOT_kts": 'jvm("desktop")'}, "cmp", "./gradlew desktopTest"),
        ({"build_DOT_gradle": "id 'com.android.application'", "gradlew": ""}, "android", "./gradlew testDebugUnitTest"),
        ({"App_DOT_xcodeproj__project_DOT_pbxproj": "SDKROOT = iphoneos;"}, "ios", ""),
        ({"App_DOT_xcodeproj__project_DOT_pbxproj": "SDKROOT = macosx;"}, "macos", ""),
        ({"hugo_DOT_toml": ""}, "web", ""),
        ({"pyproject_DOT_toml": ""}, "cli", ""),
        ({"notes_DOT_txt": ""}, "", ""),
    ],
)  # fmt: skip
def test_the_files_say_which_platform_it_is(
    tmp_path: Path, named: dict[str, str], kind: str, check: str
) -> None:
    folder = files(tmp_path, **named)
    assert platforms.detect(folder) == kind
    assert platforms.suggested_check(folder) == check


def test_the_owner_can_choose_another(tmp_path: Path) -> None:
    folder = files(tmp_path, hugo_DOT_toml="")
    assert platforms.of(folder) == "web" and platforms.of(folder, "cli") == "cli"
    assert platforms.of(folder, "nonsense") == "web"


def test_each_role_gets_the_general_skill_and_the_spec(ws: Workspace) -> None:  # noqa: F811
    for name in ("making-a-change", "android-app-spec"):
        skills.write(ws.root, name, f"text of {name}")
    given = platforms.addresses(ws.root, "worker", "android", [])
    assert [skills.name_for(ws.root, url) for url in given] == [
        "making-a-change",
        "android-app-spec",
    ]
    assert platforms.addresses(ws.root, "worker", "", []) == given[:1]
    assert platforms.addresses(ws.root, "manager", "android", []) == []
    assert platforms.addresses(ws.root, "qa", "web", []) == []  # nothing saved: nothing given


def test_the_standard_pages_are_saved_once(
    ws: Workspace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def fetch(url: str) -> str:
        asked.append(url)
        return "# page\n"

    monkeypatch.setattr(skills, "fetch", fetch)
    got, failed = platforms.fetch_standard(ws.root, ["web", "web", ""])
    assert not failed and "web-app-spec" in got and len(got) == 4
    assert "https://qref.eknath.dev/specs/web-app-spec/index.md" in asked
    assert skills.kind_of(ws.root, "web-app-spec") == "spec"
    assert platforms.fetch_standard(ws.root, ["web"]) == ([], []) and len(asked) == 4


def test_gradle_runs_only_after_the_owners_yes(
    ws: Workspace,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = files(ws.root.parent / "alpha", **COMPOSE)
    run(folder, "add", ".")
    run(folder, "commit", "-qm", "gradle")
    cfg = crew.Config()
    assert crew.project_check(ws.root, cfg, "alpha", folder) == ("./gradlew jvmTest", True)
    agent = Agent(says("CREW: DONE ok"))
    crew.run_round(ws, cfg, agent, quiet, project="alpha")
    assert "gradlew" not in " ".join(agent.calls[0][1])

    monkeypatch.setenv("KEEL_ACTOR", "crew")
    assert main(["crew", "allow", "alpha", "-w", str(ws.root.parent)]) != 0
    monkeypatch.delenv("KEEL_ACTOR")
    assert main(["crew", "allow", "alpha", "-w", str(ws.root.parent)]) == 0
    assert "./gradlew jvmTest" in capsys.readouterr().out
    agent = Agent(says("CREW: DONE ok"))
    crew.run_round(ws, cfg, agent, quiet, project="alpha")
    assert "Bash(./gradlew:*)" in " ".join(agent.calls[0][1])


def test_wider_permissions_from_the_repository_need_a_yes(
    ws: Workspace,  # noqa: F811
) -> None:
    asked = crew.Config(permission_mode="bypassPermissions", allowed_tools=["Bash"])
    kept = crew.trusted(ws.root, asked)
    assert kept.permission_mode == "acceptEdits" and "Bash" not in kept.allowed_tools
    crew.allow(ws.root, "permissions", "", crew.widened(asked))
    assert crew.trusted(ws.root, asked) == asked
    fewer = crew.Config(allowed_tools=["Read"])
    assert crew.trusted(ws.root, fewer) == fewer  # less than Keel gives needs no yes


@pytest.mark.parametrize("check", ["a,b", "x(y)", "run *", "", "'"])
def test_a_check_that_could_widen_the_list_gives_no_tool(check: str) -> None:
    assert platforms.tools_for(check) == []


def test_the_terminal_lists_and_shows_jobs(
    ws: Workspace,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    where = ["-w", str(ws.root.parent)]
    crew.run_round(
        ws, crew.Config(), Agent(says("Made it \x1b[31mred.\nCREW: DONE ok")), quiet, project="beta"
    )
    capsys.readouterr()
    assert main(["crew", "ls", *where]) == 0
    out = capsys.readouterr().out
    assert "three" in out and "$0.50" in out and "queued" in out
    assert main(["crew", "ls", "--project", "beta", *where]) == 0
    assert "alpha" not in capsys.readouterr().out
    assert main(["crew", "show", "three", *where]) == 0
    out = capsys.readouterr().out
    assert "three" in out and "\x1b" not in out
    ws.move_through(crew.TODOS, "three", "done")
    assert main(["crew", "status", *where]) == 0
    assert "for you to check" not in capsys.readouterr().out


def test_an_older_idle_runner_makes_way(ws: Workspace) -> None:  # noqa: F811
    crew.take_over(ws.root, "alpha")
    assert not crew.replaced(ws.root, "alpha")
    crew._runner_file(ws.root, "alpha").write_text("1", encoding="utf-8")
    assert isinstance(crew.replaced(ws.root, "alpha"), bool)
    crew._runner_file(ws.root, "alpha").write_text("999999", encoding="utf-8")
    assert not crew.replaced(ws.root, "alpha")  # that one is gone


def test_a_platform_is_chosen_from_the_terminal(
    ws: Workspace,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    where = ["-w", str(ws.root.parent)]
    assert main(["crew", "platform", "alpha", "ios", *where]) == 0
    assert crew.load_config(ws.root).platforms == {"alpha": "ios"}
    assert main(["crew", "platform", *where]) == 0
    assert "ios" in capsys.readouterr().out
    assert main(["crew", "platform", "alpha", "auto", *where]) == 0
    assert crew.load_config(ws.root).platforms == {}
