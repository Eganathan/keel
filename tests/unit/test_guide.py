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


def test_every_section_function_is_actually_in_the_guide() -> None:
    """A section that is written but not listed never reaches an agent, and nothing else would notice."""
    import inspect

    import keel.guide as guide

    defined = {
        fn
        for name, fn in inspect.getmembers(guide, inspect.isfunction)
        if name.startswith("_")
        and fn.__module__ == guide.__name__
        and list(inspect.signature(fn).parameters)[:1]
        and fn.__annotations__.get("return") == "list[str]"
    }
    listed = set(guide.SECTIONS)
    assert defined <= listed, sorted(f.__name__ for f in defined - listed)


def test_the_guide_carries_the_onboarding_steps_that_the_always_loaded_block_no_longer_does(
    tmp_path: Path,
) -> None:
    from keel.agents import agents_md_block
    from keel.briefing_text import HOOK_FOOTER, ONBOARDING_FOOTER
    from keel.guide import agent_guide

    ws = Workspace.init(tmp_path / ".keel", "G")
    install_tracker(ws)
    text = agent_guide(ws)
    assert "Onboarding and refresh" in text and "apply_setup" in text
    assert (
        "Onboarding steps in AGENTS.md" not in HOOK_FOOTER + ONBOARDING_FOOTER
    )  # a pointer that no longer resolves
    assert "keel agent-guide" in ONBOARDING_FOOTER and "keel-onboard" in agents_md_block()


def test_the_guide_has_a_where_things_are_section_once_quick_links_exist(tmp_path: Path) -> None:
    from keel import quicklinks
    from keel.guide import agent_guide

    ws = Workspace.init(tmp_path / ".keel", "G")
    install_tracker(ws)
    assert "Where things are" not in agent_guide(ws)
    quicklinks.install_quick_links(ws)
    assert "Where things are" in agent_guide(ws)


def test_agents_are_told_they_can_save_repeated_work_as_actions(tmp_path: Path) -> None:
    from keel.agents import agents_md_block

    ws = Workspace.init(tmp_path / ".keel", "G")
    install_tracker(ws)
    text = agent_guide(ws)
    assert "draft_action" in text and "cannot approve" in text and "list_actions" in text
    assert "draft_action" in agents_md_block()  # the always-loaded block points to it
