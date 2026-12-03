from __future__ import annotations

from pathlib import Path

import pytest
from tests.helpers import ACCOUNTS

from keel.guide import SECTIONS, agent_guide
from keel.presets import install_command_center, install_tracker
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Guide test")
    install_tracker(workspace)
    return workspace


def test_the_guide_names_the_collections_their_states_and_how_to_read(ws: Workspace) -> None:
    text = agent_guide(ws)
    for collection in ws.list_collections():
        assert f"`{collection.id}`" in text
    assert "open → " in text or "open -> " in text  # the todo states with their next states
    for command in ("keel schema", "keel list", "keel show", "keel search", "--json"):
        assert command in text
    assert "read-only" in text and "## Writing" in text


def test_the_guide_says_how_ids_and_json_look(ws: Workspace) -> None:
    text = agent_guide(ws)
    assert "lowercase letters, digits and hyphens" in text
    assert '"total"' in text and '"items"' in text  # the shape of a list


def test_recipes_appear_only_for_collections_the_workspace_has(ws: Workspace) -> None:
    text = agent_guide(ws)
    assert (
        "--field project=" in text and "--field priority=" in text
    )  # a todo with project and priority
    assert "keel add changelog" in text  # a changelog row
    bare = Workspace.init(ws.root.parent / "bare", "Bare")
    bare.create_collection(ACCOUNTS)
    small = agent_guide(bare)
    assert "keel add changelog" not in small and "test-accounts" in small


def test_the_command_center_preset_is_covered_too(tmp_path: Path) -> None:
    workspace = Workspace.init(tmp_path / "cc", "CC")
    install_command_center(workspace)
    text = agent_guide(workspace)
    assert "`now`" in text and "keel move now" in text


def test_the_guide_is_built_from_sections_so_it_can_grow(ws: Workspace) -> None:
    assert len(SECTIONS) >= 5 and all(callable(s) for s in SECTIONS)
    assert agent_guide(ws) == agent_guide(ws)  # stable: same workspace, same text
    assert "secret" in agent_guide(ws).lower()  # the rule that secrets are references
