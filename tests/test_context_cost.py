"""What Keel puts in front of an agent, in size. Every session pays for the always-loaded text, so it has a budget.

A feature that wants to add a line here must first remove or move one: the agent already learns the tools from the MCP
server, the details come on demand (`get_schema`, `keel agent-guide`, the skills), and only what every session needs
belongs in the always-loaded block. These limits are in characters; a token is about four of them.
"""

from __future__ import annotations

from pathlib import Path

from keel.agents import agents_md_block, onboard_skill_text, skill_text
from keel.briefing import briefing
from keel.briefing_text import estimate_tokens, render
from keel.cli import HOOK_BUDGET
from keel.presets import install_tracker
from keel.store import Workspace
from keel.toolspec import load_specs
from tests.helpers import make_item

BLOCK_LIMIT = 2200  # always loaded into AGENTS.md: about 550 tokens
SKILL_LIMIT = 3800  # loaded when the skill is used
ONBOARD_LIMIT = 2600


def test_the_always_loaded_block_stays_small_and_does_not_list_the_tools() -> None:
    block = agents_md_block()
    assert len(block) <= BLOCK_LIMIT, (
        f"{len(block)} characters: move detail to the skill or `get_schema`, do not grow this"
    )
    named = [name for name in load_specs() if f"`{name}`" in block]
    assert len(named) <= 6, (
        f"the block names {len(named)} tools: the MCP server already announces them"
    )


def test_the_skills_stay_within_their_budgets_and_do_not_repeat_the_block() -> None:
    assert len(skill_text()) <= SKILL_LIMIT and len(onboard_skill_text()) <= ONBOARD_LIMIT
    block_lines = {
        line.strip() for line in agents_md_block().splitlines() if len(line.strip()) > 60
    }
    repeated = [line for line in skill_text().splitlines() if line.strip() in block_lines]
    assert not repeated, f"the skill repeats the block: {repeated[:2]}"


def test_a_busy_workspace_still_fits_the_session_start_budget(tmp_path: Path) -> None:
    workspace = Workspace.init(tmp_path / ".keel", "Busy")
    install_tracker(workspace)
    for n in range(40):
        item = make_item(
            f"todo-{n}",
            collection="todos",
            title=f"A todo with a reasonably long title number {n}",
            fields={},
        )
        workspace.add_item(item)
    text = "\n".join(render(briefing(workspace, None), budget=HOOK_BUDGET))
    assert estimate_tokens(text) <= HOOK_BUDGET
    assert text.count("todo-") <= 12, "open items are listed a few at a time, with a count"


def test_stale_docs_are_a_count_and_a_few_names_not_a_list_every_session() -> None:
    data = {
        "workspace": "W",
        "scope": {"project": None, "inferred": False},
        "collections": [],
        "health": {"errors": 0, "warnings": 0},
        "onboarding": {
            "unregistered": [],
            "projects_without_docs": [],
            "stale_docs": [
                {"id": f"doc-{n}", "project": "p", "reason": "7 commits touched watched paths"}
                for n in range(10)
            ],
            "stale_total": 10,
        },
    }
    text = "\n".join(render(data))
    assert text.count("stale doc:") == 3 and "7 more stale docs" in text
