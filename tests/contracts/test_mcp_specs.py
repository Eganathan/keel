"""Contract tests for the tool specifications in spec/mcp: the specs, not the code, define the tools."""

from __future__ import annotations

from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from keel.presets import install_tracker
from keel.spec import mcp_dir
from keel.store import Workspace
from keel.tools import Toolbox, load_specs


@pytest.fixture
def box(tmp_path: Path) -> Toolbox:
    workspace = Workspace.init(tmp_path / "ws", "Contract")
    install_tracker(workspace)
    return Toolbox(workspace)


def test_every_spec_file_is_named_after_its_tool() -> None:
    specs = load_specs()
    assert {p.stem for p in mcp_dir().glob("*.json")} == set(specs)


def test_every_spec_has_an_implementation_and_the_other_way_round(box: Toolbox) -> None:
    implemented = {n[len("_tool_") :] for n in dir(box) if n.startswith("_tool_")}
    assert implemented == set(box.specs)


def test_input_schemas_are_valid_and_closed() -> None:
    for spec in load_specs().values():
        Draft202012Validator.check_schema(dict(spec.input_schema))
        assert spec.input_schema["additionalProperties"] is False, spec.name


def test_hints_match_the_tier() -> None:
    for spec in load_specs().values():
        if spec.tier == "read":
            assert spec.annotations["readOnlyHint"] is True, spec.name
        else:
            assert spec.annotations["readOnlyHint"] is False, spec.name
        assert spec.annotations["openWorldHint"] is (spec.tier == "outbound"), spec.name


def test_no_tool_is_destructive_and_only_outbound_tools_leave_the_machine() -> None:
    for spec in load_specs().values():
        assert spec.tier in {"read", "write", "outbound"}, spec.name
        assert spec.annotations["destructiveHint"] is False, spec.name
        assert "delete" not in spec.name, spec.name
