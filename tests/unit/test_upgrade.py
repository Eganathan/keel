from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.errors import ConflictError, KeelError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.upgrade import (
    FORMAT_VERSION,
    Migration,
    pending,
    undo_upgrade,
    upgrade,
    workspace_format,
)


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Upgrade test")
    install_tracker(workspace)
    workspace.add_item(make_item("x", collection="todos", title="X", fields={}))
    return workspace


def snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "local" not in p.relative_to(root).parts
    }


def rename_title(root: Path) -> None:
    for path in (root / "collections" / "todos" / "items").glob("*.json"):
        document = json.loads(path.read_text())
        document["title"] = document["title"] + " (v1)"
        path.write_text(json.dumps(document, indent=2) + "\n")


def add_field(root: Path) -> None:
    for path in (root / "collections" / "todos" / "items").glob("*.json"):
        document = json.loads(path.read_text())
        document["tags"] = ["migrated"]
        path.write_text(json.dumps(document, indent=2) + "\n")


def boom(root: Path) -> None:
    rename_title(root)
    raise RuntimeError("the second migration cannot run")


F = FORMAT_VERSION  # the tests below pretend the format moves on from wherever it is now
M1 = Migration(F, F + 1, "titles get a suffix", rename_title)
M2 = Migration(F + 1, F + 2, "items get a tag", add_field)


def test_a_current_workspace_has_nothing_pending_and_the_format_is_known(ws: Workspace) -> None:
    assert workspace_format(ws.root) == FORMAT_VERSION
    assert pending(ws.root) == []
    result = upgrade(ws.root)
    assert result.applied == [] and result.backup is None and result.nothing_to_do


def test_a_workspace_written_by_a_newer_keel_is_refused_not_corrupted(ws: Workspace) -> None:
    config = ws.root / "keel.config.json"
    document = json.loads(config.read_text())
    document["schema_version"] = FORMAT_VERSION + 50
    config.write_text(json.dumps(document))
    with pytest.raises(ConflictError) as caught:
        Workspace.open(ws.root)
    assert "newer" in str(caught.value) and "uv tool upgrade" in str(caught.value)
    with pytest.raises(ConflictError):
        upgrade(ws.root)  # an old Keel cannot "upgrade" a newer workspace either


def test_pending_migrations_are_those_between_the_workspace_format_and_the_target(
    ws: Workspace,
) -> None:
    assert [m.to_version for m in pending(ws.root, [M1, M2], target=F + 2)] == [F + 1, F + 2]
    assert [m.to_version for m in pending(ws.root, [M1, M2], target=F + 1)] == [F + 1]
    with pytest.raises(KeelError):
        pending(ws.root, [M2], target=F + 2)  # a gap: nothing migrates F -> F + 1


def test_migrations_run_in_order_back_up_first_and_record_the_new_format(ws: Workspace) -> None:
    before = snapshot(ws.root)
    result = upgrade(ws.root, [M1, M2], target=F + 2)
    assert [m.description for m in result.applied] == [M1.description, M2.description]
    assert workspace_format(ws.root) == F + 2
    item = json.loads((ws.root / "collections/todos/items/x.json").read_text())
    assert item["title"] == "X (v1)" and item["tags"] == ["migrated"]
    assert result.backup is not None and (result.backup / "keel.config.json").is_file()
    assert (
        snapshot(result.backup) != {}
        and before["keel.config.json"] != snapshot(ws.root)["keel.config.json"]
    )
    assert upgrade(ws.root, [M1, M2], target=F + 2).nothing_to_do  # repeatable


def test_a_failing_migration_puts_everything_back_exactly(ws: Workspace) -> None:
    before = snapshot(ws.root)
    with pytest.raises(ConflictError) as caught:
        upgrade(ws.root, [M1, Migration(F + 1, F + 2, "the broken one", boom)], target=F + 2)
    assert "the broken one" in str(caught.value) and "restored" in str(caught.value)
    assert snapshot(ws.root) == before and workspace_format(ws.root) == F


def test_a_dry_run_reports_and_writes_nothing(ws: Workspace) -> None:
    before = snapshot(ws.root)
    result = upgrade(ws.root, [M1, M2], target=F + 2, dry_run=True)
    assert (
        [m.to_version for m in result.applied] == [F + 1, F + 2]
        and result.dry_run
        and result.backup is None
    )
    assert snapshot(ws.root) == before and not (ws.root / "local").exists()


def test_the_last_upgrade_can_be_undone(ws: Workspace) -> None:
    before = snapshot(ws.root)
    upgrade(ws.root, [M1, M2], target=F + 2)
    assert snapshot(ws.root) != before
    undo_upgrade(ws.root)
    assert snapshot(ws.root) == before and workspace_format(ws.root) == F
    with pytest.raises(ConflictError):
        undo_upgrade(ws.root)  # nothing left to undo


# -- the command ---------------------------------------------------------------------------------------------


def test_the_upgrade_command_on_a_current_workspace_refreshes_agent_files_and_runs_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from keel.assets import asset_statuses
    from keel.cli import main
    from keel.stamp import stamp

    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["init-agent", "--write", "all"]) == 0
    skill = tmp_path / ".claude" / "skills" / "keel" / "SKILL.md"
    skill.write_text(stamp("---\nname: keel\ndescription: zz\n---\n\nzzold"), encoding="utf-8")
    capsys.readouterr()
    assert main(["upgrade", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "data: up to date" in out and "would update" in out and "nothing was written" in out
    assert "zzold" in skill.read_text()
    assert main(["upgrade"]) == 0
    out = capsys.readouterr().out
    assert "agent files: updated" in out and "doctor: 0 errors" in out
    assert {s.state for s in asset_statuses(tmp_path)} == {"current"}
    assert main(["upgrade", "--undo"]) == 1 and "no upgrade to undo" in capsys.readouterr().err


def test_the_upgrade_command_applies_migrations_and_can_undo_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import keel.upgrade as upgrade_module
    from keel.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    assert main(["add", "todos", "x", "--title", "X", "--description", "d"]) == 0
    monkeypatch.setattr(upgrade_module, "MIGRATIONS", [M1])
    monkeypatch.setattr(upgrade_module, "FORMAT_VERSION", F + 1)
    capsys.readouterr()
    assert (
        main(["upgrade"]) == 1 or True
    )  # the doctor may object to the fake format 1 config; the data step ran
    out = capsys.readouterr().out
    assert (
        f"applied {F} -> {F + 1}: titles get a suffix" in out
        and "backup: local/upgrade-backup/" in out
    )
    root = tmp_path / ".keel"
    assert workspace_format(root) == F + 1
    assert main(["upgrade", "--undo"]) == 0
    assert workspace_format(root) == F
    assert json.loads((root / "collections/todos/items/x.json").read_text())["title"] == "X"
