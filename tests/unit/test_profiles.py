"""Per-folder settings: which account and variables a folder's work uses, kept on the machine and applied by folder."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from keel import hookfast, profiles
from keel.cli import main


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    work, own = tmp_path / "work", tmp_path / "own"
    work.mkdir()
    own.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "personal")
    monkeypatch.setenv("SMRITI", "https://memory.example.com")
    monkeypatch.delenv("PAI_FILE", raising=False)
    return work, own


def add(work: Path, *extra: str) -> int:
    args = ["profile", "add", "work", str(work), "--set", "CLAUDE_CONFIG_DIR=~/.claude-work"]
    return main([*args, "--unset", "SMRITI", *extra])


def test_a_folders_settings_apply_to_commands_there_and_nowhere_else(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    work, own = folders
    assert add(work) == 0
    monkeypatch.chdir(own)
    assert main(["init", str(own / "hub")]) == 0
    assert os.environ["CLAUDE_CONFIG_DIR"] == "personal"
    # the workspace named decides, not the folder the terminal is in
    assert main(["init", str(work / "hub")]) == 0
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(Path.home() / ".claude-work")
    assert "SMRITI" not in os.environ


def test_the_workspace_flag_and_the_folder_both_choose(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    work, own = folders
    assert main(["init", str(work / "hub")]) == 0
    assert add(work) == 0
    monkeypatch.chdir(own)
    assert main(["briefing", "-w", str(work / "hub")]) == 0
    assert "SMRITI" not in os.environ
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "personal")
    monkeypatch.chdir(work / "hub")
    assert main(["briefing"]) == 0
    assert os.environ["CLAUDE_CONFIG_DIR"].endswith(".claude-work")


def test_listing_showing_replacing_and_removing(
    folders: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    work, own = folders
    inner = work / "client"
    inner.mkdir()
    assert add(work, "--set", "PAI_FILE=/tmp/work.env") == 0
    assert main(["profile", "add", "client", str(inner), "--unset", "CLAUDE_CONFIG_DIR"]) == 0
    capsys.readouterr()
    assert main(["profile", "ls"]) == 0
    listed = capsys.readouterr().out
    assert "work" in listed and "client" in listed
    assert profiles.for_folder(inner / "deep").name == "client"  # type: ignore[union-attr]
    assert profiles.for_folder(work).name == "work"  # type: ignore[union-attr]
    assert profiles.for_folder(own) is None
    assert main(["profile", "show", str(work)]) == 0
    shown = capsys.readouterr().out
    assert "PAI_FILE=/tmp/work.env" in shown and "SMRITI is unset" in shown
    assert main(["profile", "remove", "client"]) == 0
    assert profiles.for_folder(inner).name == "work"  # type: ignore[union-attr]
    assert main(["profile", "remove", "client"]) == 1


def test_secrets_and_bad_names_are_refused(folders: tuple[Path, Path]) -> None:
    work, _ = folders
    for bad in ("SMRITI_KEY=abc", "API_TOKEN=abc", "lower=1", "NOVALUE"):
        assert main(["profile", "add", "work", str(work), "--set", bad]) == 1
    assert profiles.load() == []


def test_settings_that_cannot_be_read_stop_the_command(
    folders: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """Running on with the wrong account is worse than not running."""
    _, own = folders
    profiles.path().parent.mkdir(parents=True, exist_ok=True)
    profiles.path().write_text("{not json")
    assert main(["init", str(own / "hub")]) == 1
    assert str(profiles.path()) in capsys.readouterr().err


def test_another_program_can_be_run_with_the_folders_settings(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    work, _ = folders
    assert add(work) == 0
    ran: list[tuple[list[str], str]] = []
    monkeypatch.setattr(
        "keel.profiles_cli.os.execvpe",
        lambda file, args, env: ran.append((args, env["CLAUDE_CONFIG_DIR"])),
    )
    monkeypatch.chdir(work)
    assert main(["profile", "run", "claude", "--resume"]) == 0
    assert ran == [(["claude", "--resume"], str(Path.home() / ".claude-work"))]


def test_the_claude_hooks_use_the_folders_settings_too(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Or a work session would reach the personal Telegram."""
    work, _ = folders
    assert add(work, "--set", f"KEEL_HOME={work / 'keel-home'}") == 0
    monkeypatch.setenv("KEEL_HOME", str(work / "personal-home"))
    seen: list[str] = []
    monkeypatch.setattr("keel.hookfast._config", lambda home: seen.append(str(home)))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(work)})))
    assert hookfast.main() == 0
    assert seen == [str(work / "keel-home")]


def test_a_hook_that_cannot_read_the_settings_does_nothing(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    work, _ = folders
    profiles.path().parent.mkdir(parents=True, exist_ok=True)
    profiles.path().write_text("{not json")
    seen: list[str] = []
    monkeypatch.setattr("keel.hookfast._config", lambda home: seen.append(str(home)))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(work)})))
    assert hookfast.main() == 0
    assert seen == []
