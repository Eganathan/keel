from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.doctor import Finding
from keel.health import (
    apply_repairs,
    check_drift,
    plan_repairs,
    probe,
    undo_repairs,
)
from keel.store import Workspace


def only(findings: list[Finding], code: str) -> Finding:
    found = [f for f in findings if f.code == code]
    assert len(found) == 1, findings
    return found[0]


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# -- probes ---------------------------------------------------------------------------------------------


def test_a_healthy_workspace_passes_every_probe(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    assert probe(workspace.root) == []


def test_probe_never_writes(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    before = snapshot(workspace.root)
    probe(workspace.root)
    assert snapshot(workspace.root) == before


def test_a_workspace_the_tools_cannot_read_fails_a_probe_without_quoting_files(
    workspace: Workspace,
) -> None:
    workspace.add_item(make_item())
    item = workspace.root / "collections" / "test-accounts" / "items" / "staging-admin.json"
    item.write_text("{\n", encoding="utf-8")
    findings = probe(workspace.root)
    assert findings
    assert {f.code for f in findings} == {"probe"}
    assert all(f.severity == "error" for f in findings)


def test_a_slow_tool_is_a_warning_not_an_error(workspace: Workspace) -> None:
    findings = probe(workspace.root, limit=-1.0)  # every call is "too slow"
    assert findings
    assert {f.code for f in findings} == {"slow"}
    assert all(f.severity == "warning" for f in findings)


def test_a_folder_that_is_not_a_workspace_fails_one_probe(tmp_path: Path) -> None:
    findings = probe(tmp_path)
    assert [f.code for f in findings] == ["probe"]


# -- drift ----------------------------------------------------------------------------------------------


@dataclass
class FakeHash:
    mode: str
    value: str


class FakeFile:
    def __init__(self, path: Path, name: str, content: bytes | None) -> None:
        self._path = path
        self.name = name
        self.hash = None if content is None else FakeHash("sha256", _digest(content))

    def __str__(self) -> str:
        return self.name

    def locate(self) -> Path:
        return self._path


def _digest(content: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()


def make_files(tmp_path: Path, files: dict[str, bytes]) -> list[FakeFile]:
    out = []
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        out.append(FakeFile(path, name, content))
    return out


def test_untouched_core_files_report_nothing(tmp_path: Path) -> None:
    files = make_files(tmp_path, {"keel/a.py": b"print(1)\n", "keel/b.py": b"print(2)\n"})
    assert check_drift(files) == []


def test_an_edited_core_file_is_reported_by_name(tmp_path: Path) -> None:
    files = make_files(tmp_path, {"keel/a.py": b"print(1)\n"})
    (tmp_path / "keel/a.py").write_bytes(b"print('edited')\n")
    finding = only(check_drift(files), "drift")
    assert finding.severity == "warning"
    assert "keel/a.py" in finding.message
    assert "overrides" in finding.message
    assert "edited" not in finding.message


def test_a_missing_core_file_is_reported(tmp_path: Path) -> None:
    files = make_files(tmp_path, {"keel/a.py": b"print(1)\n"})
    (tmp_path / "keel/a.py").unlink()
    assert "keel/a.py" in only(check_drift(files), "drift").message


def test_files_without_a_recorded_hash_and_non_core_files_are_ignored(tmp_path: Path) -> None:
    files = make_files(tmp_path, {"keel/pyc.pyc": b"x", "other/tool.py": b"y"})
    files.append(FakeFile(tmp_path / "keel/norecord.py", "keel/norecord.py", None))
    (tmp_path / "other/tool.py").write_bytes(b"changed")
    assert check_drift(files) == []


# -- repairs --------------------------------------------------------------------------------------------


def leave_temp_file(workspace: Workspace) -> Path:
    stray = workspace.root / "collections" / "test-accounts" / "items" / ".tmp-abc.json"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("{", encoding="utf-8")
    return stray


def test_a_healthy_workspace_needs_no_repair(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    assert plan_repairs(workspace.root) == []


def test_planning_never_writes(workspace: Workspace) -> None:
    leave_temp_file(workspace)
    (workspace.root / "local").mkdir()
    (workspace.root / ".gitignore").write_text("*.log\n", encoding="utf-8")
    before = snapshot(workspace.root)
    assert len(plan_repairs(workspace.root)) == 2
    assert snapshot(workspace.root) == before


def test_a_leftover_temp_file_is_moved_aside_not_deleted_and_can_be_put_back(
    workspace: Workspace,
) -> None:
    stray = leave_temp_file(workspace)
    backup = apply_repairs(workspace.root, plan_repairs(workspace.root))
    assert backup is not None
    assert not stray.exists()
    moved = list(backup.rglob(".tmp-abc.json"))
    assert len(moved) == 1 and moved[0].read_text(encoding="utf-8") == "{"
    undo_repairs(workspace.root, backup)
    assert stray.read_text(encoding="utf-8") == "{"


def test_the_local_folder_gets_git_ignored_and_the_change_can_be_undone(
    workspace: Workspace,
) -> None:
    (workspace.root / "local").mkdir()
    ignore = workspace.root / ".gitignore"
    ignore.write_text("*.log\n", encoding="utf-8")
    before = ignore.read_text(encoding="utf-8") if ignore.is_file() else None
    plans = plan_repairs(workspace.root)
    assert [p.kind for p in plans] == ["gitignore"]
    backup = apply_repairs(workspace.root, plans)
    assert backup is not None
    assert "local/" in ignore.read_text(encoding="utf-8").splitlines()
    assert plan_repairs(workspace.root) == []
    undo_repairs(workspace.root, backup)
    assert (ignore.read_text(encoding="utf-8") if ignore.is_file() else None) == before


def test_repairs_never_touch_real_items(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    leave_temp_file(workspace)
    item = workspace.root / "collections" / "test-accounts" / "items" / "staging-admin.json"
    kept = item.read_bytes()
    apply_repairs(workspace.root, plan_repairs(workspace.root))
    assert item.read_bytes() == kept


def test_nothing_to_repair_makes_no_backup(workspace: Workspace) -> None:
    assert apply_repairs(workspace.root, []) is None
    assert not (workspace.root / "local" / "repair-backup").exists()


def test_undo_refuses_a_folder_that_is_not_a_backup(workspace: Workspace, tmp_path: Path) -> None:
    with pytest.raises(Exception, match="backup"):
        undo_repairs(workspace.root, tmp_path)
