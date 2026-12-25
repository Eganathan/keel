"""The data-format promise: format 1 is frozen, and the step from the alpha format (0) changes only the version line.

A workspace is people's real work, so what a release may do to its files is written down (docs/stability.md) and
tested here: the migration touches nothing but `schema_version`, can be run twice, and is undone by the backup."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from keel.doctor import diagnose
from keel.model import SCHEMA_VERSION
from keel.store import Workspace
from keel.upgrade import FORMAT_VERSION, pending, undo_upgrade, upgrade, workspace_format

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a2"


@pytest.fixture
def old(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURE, tmp_path / "p")
    return tmp_path / "p" / ".keel"


def documents(root: Path) -> dict[str, object]:
    return {
        p.relative_to(root).as_posix(): json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(root.rglob("*.json"))
        if "local" not in p.relative_to(root).parts
    }


def test_the_format_is_one_and_the_schemas_and_examples_agree() -> None:
    assert SCHEMA_VERSION == FORMAT_VERSION == 1
    for name in ("item", "config", "collection", "workflow"):
        schema = json.loads(
            (ROOT / "spec" / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8")
        )
        assert schema["properties"]["schema_version"] == {"const": 1}, name
    for path in (ROOT / "spec" / "examples").glob("*.json"):
        if path.name.startswith(("connectors", "action")):
            continue  # the per-machine connectors file keeps its own version; action files are not workspace documents
        assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1, path.name


def test_the_policy_is_written_down() -> None:
    text = (ROOT / "docs" / "stability.md").read_text(encoding="utf-8").lower()
    for phrase in ("schema_version", "optional", "keel upgrade", "backup", "never deletes"):
        assert phrase in text, phrase


def test_the_alpha_format_is_brought_to_one_changing_only_the_version_line(old: Path) -> None:
    before = documents(old)
    assert workspace_format(old) == 0 and [m.to_version for m in pending(old)] == [1]
    upgrade(old)
    after = documents(old)
    assert workspace_format(old) == 1 and before.keys() == after.keys()
    changed = 0
    for name, document in before.items():
        assert isinstance(document, dict)
        expected = {
            **document,
            **({"schema_version": 1} if document.get("schema_version") == 0 else {}),
        }
        assert after[name] == expected, name
        changed += document.get("schema_version") == 0
    assert changed > 5  # the config, collections, workflows and items were all moved


def test_the_step_keeps_each_file_byte_for_byte_except_the_version_number(old: Path) -> None:
    texts = {
        p: p.read_text(encoding="utf-8") for p in old.rglob("*.json") if "local" not in p.parts
    }
    upgrade(old)
    for path, text in texts.items():
        now = path.read_text(encoding="utf-8")
        assert now.replace('"schema_version": 1', '"schema_version": 0', 1) == text, path.name


def test_running_it_again_does_nothing_and_the_backup_restores_the_old_format(old: Path) -> None:
    first = upgrade(old)
    assert first.backup is not None and not first.nothing_to_do
    assert upgrade(old).nothing_to_do
    undo_upgrade(old)
    assert workspace_format(old) == 0 and 'schema_version": 0' in (
        old / "keel.config.json"
    ).read_text(encoding="utf-8")


def test_an_upgraded_workspace_opens_and_is_healthy(old: Path) -> None:
    upgrade(old)
    ws = Workspace.open(old)
    assert sum(len(ws.list_items(c.id)) for c in ws.list_collections()) > 0
    assert diagnose(old).errors == 0


A3 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a3"
A4 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a4"
A5 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a5"
A6 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a6"
A7 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a7"
A8 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a8"
A9 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a9"
A11 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a11"
A12 = ROOT / "tests" / "fixtures" / "workspaces" / "0.1.0a12"


@pytest.mark.parametrize(
    "fixture",
    [A3, A4, A5, A6, A7, A8, A9, A11, A12],
    ids=["a3", "a4", "a5", "a6", "a7", "a8", "a9", "a11", "a12"],
)
def test_a_workspace_made_by_a_frozen_release_is_current_and_healthy(
    tmp_path: Path, fixture: Path
) -> None:
    """Each fixture was made by that release (a3 was the first of format 1). Every later Keel must open it as it is."""
    shutil.copytree(fixture, tmp_path / "p")
    root = tmp_path / "p" / ".keel"
    assert workspace_format(root) == 1 and pending(root) == []
    before = documents(root)
    upgrade(root)  # nothing to do: it must not touch a current workspace
    assert documents(root) == before
    report = diagnose(root).to_document()
    assert report["errors"] == 0, report
    assert [i.id for i in Workspace.open(root).list_items("todos")] == [
        "add-login"
    ]  # it opens and reads


@pytest.mark.parametrize(
    "fixture",
    [A3, A4, A5, A6, A7, A8, A9, A11, A12],
    ids=["a3", "a4", "a5", "a6", "a7", "a8", "a9", "a11", "a12"],
)
def test_the_example_actions_in_the_fixture_are_found_and_wait_for_approval(
    tmp_path: Path, fixture: Path
) -> None:
    from keel import actions

    shutil.copytree(fixture, tmp_path / "p")
    rows = actions.listing(tmp_path / "p" / ".keel")
    shipped = {p.name for p in (fixture / ".keel" / "actions").iterdir()}
    assert shipped >= {"daily", "stacking-guard"}
    assert {r.id: r.status for r in rows} == dict.fromkeys(shipped, "unapproved")
