"""Setup asks for the permissions the chosen features need, once, as exact rules a person says yes to."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel import notify, permissions
from keel.cli import main
from keel.presets import install_tracker
from keel.setup import setup_steps
from keel.store import Workspace
from keel.tools import Toolbox


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setenv("KEEL_HOME", str(tmp_path / "keel-home"))
    monkeypatch.setenv("KEEL_CLAUDE_SETTINGS", str(tmp_path / "user-claude" / "settings.json"))
    workspace = Workspace.init(tmp_path / "proj" / ".keel", "Proj")
    install_tracker(workspace)
    return workspace


def turn_telegram_on(tmp_path: Path) -> None:
    notify.save_config(tmp_path / "keel-home", notify.Config(token_ref="env:X", chat_id="1"))


def local_settings(ws: Workspace) -> Path:
    return ws.root.parent / ".claude" / "settings.local.json"


def test_the_push_rule_is_offered_only_when_telegram_is_set_up(
    ws: Workspace, tmp_path: Path
) -> None:
    assert {s.id for s in permissions.suggestions(ws)} == {"keel-tools", "keel-read"}
    turn_telegram_on(tmp_path)
    assert {s.id for s in permissions.suggestions(ws)} == {
        "keel-tools",
        "keel-read",
        "git-push-main",
    }


def test_a_rule_already_allowed_in_any_settings_file_counts_as_done(
    ws: Workspace, tmp_path: Path
) -> None:
    turn_telegram_on(tmp_path)
    user = tmp_path / "user-claude" / "settings.json"
    user.parent.mkdir(parents=True)
    user.write_text(json.dumps({"permissions": {"allow": ["mcp__keel"]}}))
    project = ws.root.parent / ".claude"
    project.mkdir()
    (project / "settings.json").write_text(
        json.dumps({"permissions": {"allow": ["Bash(git push origin main)"]}})
    )
    assert [s.id for s in permissions.missing(ws)] == ["keel-read"]


def test_adding_merges_with_what_is_there_keeps_a_backup_and_is_idempotent(
    ws: Workspace, tmp_path: Path
) -> None:
    turn_telegram_on(tmp_path)
    path = local_settings(ws)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"model": "x", "permissions": {"allow": ["Read"], "deny": ["Bash(rm -rf *)"]}})
    )
    written = permissions.add(ws, ["git-push-main"])
    assert written == ["Bash(git push origin main)"]
    settings = json.loads(path.read_text())
    assert settings["model"] == "x" and settings["permissions"]["deny"] == ["Bash(rm -rf *)"]
    assert settings["permissions"]["allow"] == ["Read", "Bash(git push origin main)"]
    assert json.loads(path.with_name("settings.local.json.keel-backup").read_text())["permissions"][
        "allow"
    ] == ["Read"]
    assert permissions.add(ws, ["git-push-main"]) == []  # nothing new the second time


def test_a_settings_file_that_is_not_understood_is_never_overwritten(ws: Workspace) -> None:
    path = local_settings(ws)
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    with pytest.raises(ValueError):
        permissions.add(ws, ["keel-tools"])
    assert path.read_text() == "{not json"


def test_the_command_needs_a_person_at_a_terminal_and_a_yes(
    ws: Workspace, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = ["--workspace", str(ws.root)]
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(["permissions", "add", *where]) == 2
    assert not local_settings(ws).exists()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    assert main(["permissions", "add", *where]) == 1 and not local_settings(ws).exists()
    monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
    capsys.readouterr()
    assert main(["permissions", "add", *where]) == 0
    assert "mcp__keel" in json.loads(local_settings(ws).read_text())["permissions"]["allow"]
    assert "added" in capsys.readouterr().out


def test_the_listing_shows_the_exact_rules_and_where_each_stands(
    ws: Workspace, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    turn_telegram_on(tmp_path)
    capsys.readouterr()
    assert main(["permissions", "--workspace", str(ws.root)]) == 0
    out = capsys.readouterr().out
    assert "Bash(git push origin main)" in out and "mcp__keel" in out and "not allowed yet" in out


def test_setup_asks_once_and_is_done_after_a_yes_or_a_no_thanks(
    ws: Workspace, tmp_path: Path
) -> None:
    def step() -> dict[str, object]:
        return next(s for s in setup_steps(ws) if s.id == "permissions").to_document()

    assert step()["state"] == "decide" and "keel permissions add" in str(step()["action"])
    permissions.decline(ws)
    assert step()["state"] == "done"
    (ws.root / "local" / "permissions-declined").unlink()
    permissions.add(ws, [s.id for s in permissions.missing(ws)])
    assert step()["state"] == "done"
    names = {s["id"] for s in Toolbox(ws, client="cli").call("setup_status", {})["steps"]}
    assert "permissions" in names
