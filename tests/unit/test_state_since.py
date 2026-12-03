"""Items remember the day they entered their current state; the workspace remembers how long to keep finished work."""

from __future__ import annotations

import datetime
import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from tests.helpers import make_item

from keel.doctor import diagnose
from keel.errors import ValidationError
from keel.model import Item
from keel.presets import install_tracker
from keel.store import Workspace

TODAY = datetime.date.today().isoformat()
LONG_AGO = "2026-01-02"


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Flow")
    install_tracker(workspace)
    return workspace


def todo(item_id: str = "a", **kw: object) -> Item:
    return make_item(item_id, collection="todos", fields={}, **kw)  # type: ignore[arg-type]


def test_a_new_item_with_a_workflow_starts_today(ws: Workspace) -> None:
    assert ws.add_item(todo()).state_since == TODAY


def test_an_item_without_a_workflow_has_no_state_date(workspace: Workspace) -> None:
    assert workspace.add_item(make_item()).state_since is None


def test_a_move_sets_the_date_to_today_and_nothing_else_does(ws: Workspace) -> None:
    ws.add_item(replace(todo(), state="open", state_since=LONG_AGO), keep_state=True)
    assert ws.get_item("todos", "a").state_since == LONG_AGO
    ws.update_item(replace(ws.get_item("todos", "a"), title="Renamed"))
    assert ws.get_item("todos", "a").state_since == LONG_AGO  # an edit is not a state change
    assert ws.move("todos", "a", "in-progress").state_since == TODAY


def test_an_importer_can_bring_history_with_its_date(ws: Workspace) -> None:
    item = replace(todo(), state="done", state_since=LONG_AGO)
    assert ws.add_item(item, keep_state=True).state_since == LONG_AGO


def test_the_date_is_validated_and_the_doctor_checks_it(ws: Workspace) -> None:
    with pytest.raises(ValidationError):
        ws.add_item(replace(todo(), state="open", state_since="yesterday"), keep_state=True)
    ws.add_item(todo())
    path = ws.root / "collections" / "todos" / "items" / "a.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["state_since"] = "never"
    path.write_text(json.dumps(doc), encoding="utf-8")
    findings = [f for f in diagnose(ws.root, {}).findings if "state_since" in f.message]
    assert findings and findings[0].severity == "error"


def test_the_item_schema_knows_the_property() -> None:
    schema = json.loads(
        (Path(__file__).resolve().parents[2] / "spec/schemas/item.schema.json").read_text()
    )
    assert "state_since" in schema["properties"]
    Draft202012Validator.check_schema(schema)


def test_retention_defaults_to_ninety_days_and_can_be_set(ws: Workspace) -> None:
    assert ws.retention_days == 90
    ws.set_retention_days(30)
    assert Workspace.open(ws.root).retention_days == 30
    for bad in (0, -5):
        with pytest.raises(ValidationError):
            ws.set_retention_days(bad)
    assert diagnose(ws.root, {}).ok
