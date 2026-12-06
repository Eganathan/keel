from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.doctor import Finding, diagnose
from keel.model import SCHEMA_VERSION, Collection, FieldDef
from keel.presets import install_tracker
from keel.secrets import SecretRef
from keel.store import Workspace
from keel.tools import Toolbox


def codes(findings: list[Finding]) -> set[str]:
    return {f.code for f in findings}


def only(findings: list[Finding], code: str) -> Finding:
    found = [f for f in findings if f.code == code]
    assert len(found) == 1, findings
    return found[0]


def write(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def item_file(ws: Workspace, collection: str, item_id: str) -> Path:
    return ws.root / "collections" / collection / "items" / f"{item_id}.json"


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


NO_ENV: Mapping[str, str] = {}


def test_a_healthy_workspace_has_no_findings(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    report = diagnose(workspace.root, NO_ENV)
    assert report.findings == []
    assert report.ok
    assert report.counts == {"workflows": 0, "collections": 2, "items": 1}


def test_the_tracker_preset_is_healthy(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "Tracker")
    install_tracker(ws, definition_of_done=True)
    assert diagnose(ws.root, NO_ENV).findings == []


def test_doctor_never_writes(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    item_file(workspace, "test-accounts", "staging-admin").with_name(".tmp-x.json").write_text("{")
    before = snapshot(workspace.root)
    diagnose(workspace.root, NO_ENV)
    assert snapshot(workspace.root) == before


def test_a_folder_that_is_not_a_workspace_is_one_error(tmp_path: Path) -> None:
    report = diagnose(tmp_path, NO_ENV)
    assert not report.ok
    assert codes(report.findings) == {"missing"}


def test_invalid_json_is_reported_with_the_file_and_line(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    item_file(workspace, "test-accounts", "staging-admin").write_text("{\n", encoding="utf-8")
    finding = only(diagnose(workspace.root, NO_ENV).findings, "invalid-json")
    assert finding.severity == "error"
    assert finding.where == "collections/test-accounts/items/staging-admin.json"
    assert "line" in finding.message


def test_one_broken_file_does_not_hide_the_others(workspace: Workspace) -> None:
    workspace.add_item(make_item("good"))
    workspace.add_item(make_item("bad"))
    workspace.add_item(make_item("worse", parent="good"))
    item_file(workspace, "test-accounts", "bad").write_text("nope", encoding="utf-8")
    write(workspace.root / "collections" / "product-links" / "collection.json", {"id": "x"})
    found = codes(diagnose(workspace.root, NO_ENV).findings)
    assert {"invalid-json", "schema"} <= found


def test_a_schema_violation_is_reported_without_the_value(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    path = item_file(workspace, "test-accounts", "staging-admin")
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["title"]
    document["fields"]["password"] = "hunter2-fake"
    write(path, document)
    findings = diagnose(workspace.root, NO_ENV).findings
    assert "schema" in codes(findings)
    assert "hunter2-fake" not in json.dumps([f.__dict__ for f in findings])


def test_the_id_must_match_the_file_and_folder(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    path = item_file(workspace, "test-accounts", "staging-admin")
    document = json.loads(path.read_text(encoding="utf-8"))
    write(path, {**document, "id": "other", "collection": "product-links"})
    messages = [
        f.message for f in diagnose(workspace.root, NO_ENV).findings if f.code == "mismatch"
    ]
    assert len(messages) == 2


def test_an_item_that_does_not_fit_its_collection(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    path = item_file(workspace, "test-accounts", "staging-admin")
    document = json.loads(path.read_text(encoding="utf-8"))
    document["fields"]["unknown_field"] = "x"
    document["fields"]["visits"] = "many"
    write(path, document)
    findings = [f for f in diagnose(workspace.root, NO_ENV).findings if f.code == "inconsistent"]
    text = " ".join(f.message for f in findings)
    assert "unknown_field" in text and "visits" in text


def test_a_missing_parent_and_a_cycle(workspace: Workspace) -> None:
    workspace.add_item(make_item("a"))
    workspace.add_item(make_item("b"))
    for item_id, parent in (("a", "b"), ("b", "a")):
        path = item_file(workspace, "test-accounts", item_id)
        write(path, {**json.loads(path.read_text(encoding="utf-8")), "parent": parent})
    workspace.add_item(make_item("c"))
    path = item_file(workspace, "test-accounts", "c")
    write(path, {**json.loads(path.read_text(encoding="utf-8")), "parent": "ghost"})
    text = " ".join(f.message for f in diagnose(workspace.root, NO_ENV).findings)
    assert "cycle" in text
    assert "ghost" in text


def test_a_state_outside_the_workflow(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "T")
    install_tracker(ws)
    ws.add_item(make_item("t", collection="todos", fields={}))
    path = item_file(ws, "todos", "t")
    write(path, {**json.loads(path.read_text(encoding="utf-8")), "state": "nonsense"})
    finding = only(diagnose(ws.root, NO_ENV).findings, "inconsistent")
    assert "state" in finding.message


def test_a_collection_naming_a_missing_workflow(workspace: Workspace) -> None:
    path = workspace.root / "collections" / "product-links" / "collection.json"
    write(path, {**json.loads(path.read_text(encoding="utf-8")), "workflow": "ghost"})
    finding = only(diagnose(workspace.root, NO_ENV).findings, "missing")
    assert finding.where == "collections/product-links/collection.json"


def test_workflow_problems(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "ws", "T")
    states = [{"id": "new", "title": "New", "initial": True}, {"id": "lost", "title": "Lost"}]
    base = {
        "schema_version": SCHEMA_VERSION,
        "title": "Flow",
        "description": "Broken.",
        "states": states,
    }
    write(
        ws.root / "workflows" / "bad-move.json",
        {**base, "id": "bad-move", "moves": [{"from": "new", "to": "nowhere"}]},
    )
    rule = {"type": "require_related", "field": "f", "collection": "ghost"}
    write(
        ws.root / "workflows" / "odd.json",
        {**base, "id": "odd", "moves": [{"from": "new", "to": "new", "rules": [rule]}]},
    )
    findings = diagnose(ws.root, NO_ENV).findings
    text = " ".join(f.message for f in findings)
    assert "nowhere" in text
    assert "ghost" in text
    assert only(findings, "unreachable").severity == "warning"


def test_an_unset_secret_variable_is_a_warning_naming_only_the_variable(
    workspace: Workspace,
) -> None:
    fake = "not-a-real-secret-" + "value"
    workspace.add_item(
        make_item(fields={"email": "a@example.com", "password": SecretRef("env", "KEEL_FAKE_PW")})
    )
    finding = only(diagnose(workspace.root, {}).findings, "secret")
    assert finding.severity == "warning"
    assert "KEEL_FAKE_PW" in finding.message
    report = diagnose(workspace.root, {"KEEL_FAKE_PW": fake})
    assert report.findings == []


def test_a_path_that_does_not_exist_is_a_warning(tmp_path: Path) -> None:
    project = tmp_path / "project"
    ws = Workspace.init(project / ".keel", "T")
    ws.create_collection(Collection("docs", "Docs", "Docs.", fields=(FieldDef("k", "text"),)))
    (project / "notes").mkdir()
    (project / "notes" / "here.md").write_text("# here", encoding="utf-8")
    ws.add_item(make_item("here", collection="docs", fields={}))
    ws.add_item(make_item("gone", collection="docs", fields={}))
    for item_id, relative in (("here", "notes/here.md"), ("gone", "notes/gone.md")):
        path = item_file(ws, "docs", item_id)
        write(path, {**json.loads(path.read_text(encoding="utf-8")), "path": relative})
    finding = only(diagnose(ws.root, NO_ENV).findings, "path")
    assert finding.severity == "warning"
    assert finding.where.endswith("gone.json")


def test_leftover_temporary_files_are_warnings(workspace: Workspace) -> None:
    items = workspace.root / "collections" / "test-accounts" / "items"
    items.mkdir(parents=True, exist_ok=True)
    (items / ".tmp-abc.json").write_text("{", encoding="utf-8")
    finding = only(diagnose(workspace.root, NO_ENV).findings, "stray")
    assert finding.severity == "warning"
    assert diagnose(workspace.root, NO_ENV).ok


def test_the_doctor_tool_is_read_only_and_available_when_read_only(workspace: Workspace) -> None:
    workspace.add_item(make_item())
    box = Toolbox(workspace, read_only=True)
    assert "doctor" in {t.name for t in box.tools()}
    result = box.call("doctor")
    assert result["ok"] is True
    assert result["errors"] == 0 and result["warnings"] == 0
    assert result["counts"]["items"] == 1
    assert not (workspace.root / "local" / "audit.jsonl").exists()


@pytest.mark.parametrize("damage", [True, False])
def test_the_doctor_tool_reports_findings(workspace: Workspace, damage: bool) -> None:
    workspace.add_item(make_item())
    if damage:
        item_file(workspace, "test-accounts", "staging-admin").write_text("{", encoding="utf-8")
    result = Toolbox(workspace).call("doctor")
    assert result["ok"] is (not damage)
    assert bool(result["findings"]) is damage


def test_a_missing_linked_file_says_which_folder_it_was_looked_for_in(workspace: Workspace) -> None:
    workspace.add_item(replace(make_item(), path="notes/gone.md"))
    finding = only(diagnose(workspace.root, NO_ENV).findings, "path")
    assert "folder that holds .keel" in finding.message and "--root" in finding.message
