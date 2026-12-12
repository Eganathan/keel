from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel.agents import BEGIN, END, agents_md_block, apply_block, skill_text
from keel.cli import main
from keel.tools import load_specs


def test_the_always_loaded_block_states_the_safety_rules_and_where_the_detail_is() -> None:
    text = agents_md_block()
    assert (
        "briefing" in text
        and "move_item" in text
        and "get_schema" in text
        and "keel agent-guide" in text
    )
    assert "secret" in text.lower() and "delete" in text.lower() and "preview" in text.lower()
    assert "/mcp" in text and "keel list" in text  # what to do when the tools are missing


def test_every_tool_is_covered_by_the_server_and_the_skill_names_the_ones_a_task_needs() -> None:
    """The MCP server announces every tool itself, so the instructions do not list them (see test_context_cost)."""
    skill = skill_text()
    for name in (
        "briefing",
        "search",
        "list_items",
        "move_item",
        "dry_run",
        "start_item",
        "finish_item",
        "doctor",
        "send_message",
        "get_mode",
        "draft_feedback",
    ):
        assert name in skill, name
    assert set(load_specs()) >= {"briefing", "move_item", "get_schema"}


def test_the_instructions_hold_no_personal_or_secret_data() -> None:
    for text in (agents_md_block(), skill_text()):
        assert "@" not in text.replace("@keel", "")
        assert "http" not in text


def test_the_skill_has_claude_frontmatter() -> None:
    text = skill_text()
    assert text.startswith("---\nname: keel\ndescription: ")
    assert text.count("---") >= 2


def test_apply_block_creates_updates_and_keeps_the_rest() -> None:
    block = f"{BEGIN}\nfirst\n{END}\n"
    created = apply_block("", block)
    assert created == block
    existing = f"# My rules\n\nkeep this\n\n{BEGIN}\nold\n{END}\n\nand this\n"
    updated = apply_block(existing, block)
    assert "old" not in updated and "first" in updated
    assert updated.startswith("# My rules\n\nkeep this") and updated.endswith("and this\n")
    assert apply_block(updated, block) == updated  # repeatable
    appended = apply_block("# Plain file\n", block)
    assert appended.startswith("# Plain file\n") and appended.endswith(block)


def test_a_half_open_block_is_refused() -> None:
    with pytest.raises(ValueError):
        apply_block(f"text\n{BEGIN}\nno end\n", f"{BEGIN}\nx\n{END}\n")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    return tmp_path


def test_init_agent_prints_by_default_and_writes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init-agent"]) == 0
    assert "get_schema" in capsys.readouterr().out
    assert not (project / "AGENTS.md").exists()
    assert not (project / ".claude").exists()


def test_init_agent_writes_the_skill(project: Path) -> None:
    assert main(["init-agent", "--write", "skill"]) == 0
    skill = project / ".claude" / "skills" / "keel" / "SKILL.md"
    assert skill.read_text().startswith("---\nname: keel")
    assert main(["init-agent", "--write", "skill"]) == 0  # repeatable


def test_init_agent_writes_a_block_into_agents_md(project: Path) -> None:
    (project / "AGENTS.md").write_text("# Rules\n\nBe kind.\n", encoding="utf-8")
    assert main(["init-agent", "--write", "agents-md"]) == 0
    first = (project / "AGENTS.md").read_text()
    assert first.startswith("# Rules\n\nBe kind.\n") and BEGIN in first
    assert main(["init-agent", "--write", "agents-md"]) == 0
    assert (project / "AGENTS.md").read_text() == first


def test_init_agent_can_write_both(project: Path) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    assert (project / "AGENTS.md").is_file()
    assert (project / ".claude" / "skills" / "keel" / "SKILL.md").is_file()


def test_dir_chooses_the_project_folder(
    project: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    assert main(["init-agent", "--write", "agents-md", "--dir", str(elsewhere)]) == 0
    assert (elsewhere / "AGENTS.md").is_file()
    assert not (project / "AGENTS.md").exists()


# -- the session-start hook ---------------------------------------------------------------------------------


def test_the_hook_is_added_and_everything_else_is_kept() -> None:
    from keel.agents import apply_session_hook
    from keel.wiring import HOOK_COMMAND

    created = json.loads(apply_session_hook(""))
    hook = created["hooks"]["SessionStart"][0]["hooks"][0]
    assert hook["command"] == HOOK_COMMAND and hook["type"] == "command"

    existing = json.dumps(
        {
            "permissions": {"allow": ["Bash(ls)"]},
            "hooks": {
                "SessionStart": [{"hooks": [{"type": "command", "command": "other.sh"}]}],
                "PostToolUse": [{"matcher": "Edit", "hooks": []}],
            },
        }
    )
    merged = json.loads(apply_session_hook(existing))
    assert merged["permissions"] == {"allow": ["Bash(ls)"]}
    assert merged["hooks"]["PostToolUse"] == [{"matcher": "Edit", "hooks": []}]
    commands = [h["command"] for g in merged["hooks"]["SessionStart"] for h in g["hooks"]]
    assert commands == ["other.sh", HOOK_COMMAND]
    assert apply_session_hook(json.dumps(merged)) == apply_session_hook(
        apply_session_hook(existing)
    )


def test_a_settings_file_that_is_not_json_is_refused() -> None:
    from keel.agents import apply_session_hook

    for bad in ("{ nope", "[]", '{"hooks": []}', '{"hooks": {"SessionStart": {}}}'):
        with pytest.raises(ValueError):
            apply_session_hook(bad)


def test_init_agent_writes_the_hook_into_settings(project: Path) -> None:
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"model": "x"}', encoding="utf-8")
    assert main(["init-agent", "--write", "hooks"]) == 0
    first = settings.read_text()
    data = json.loads(first)
    assert data["model"] == "x" and "SessionStart" in data["hooks"]
    assert main(["init-agent", "--write", "hooks"]) == 0
    assert settings.read_text() == first


def test_all_does_not_touch_settings(project: Path) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    assert not (project / ".claude" / "settings.json").exists()


def test_a_broken_settings_file_is_not_overwritten(project: Path) -> None:
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{ nope", encoding="utf-8")
    assert main(["init-agent", "--write", "hooks"]) == 1
    assert settings.read_text() == "{ nope"


def test_briefing_hook_mode_emits_session_context(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["briefing", "--hook"]) == 0
    out = json.loads(capsys.readouterr().out)
    context = out["hookSpecificOutput"]
    assert context["hookEventName"] == "SessionStart"
    assert "Keel" in context["additionalContext"] and "keel" in context["additionalContext"].lower()


def test_briefing_hook_mode_is_silent_without_a_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["briefing", "--hook"]) == 0
    assert capsys.readouterr().out == ""


# -- the MCP registration -------------------------------------------------------------------------------------


def test_the_mcp_server_is_registered_once_and_everything_else_is_kept() -> None:
    from keel.agents import apply_mcp_server

    created = json.loads(apply_mcp_server(""))
    assert created["mcpServers"]["keel"] == {"command": "keel", "args": ["mcp"]}  # no machine paths
    existing = json.dumps(
        {"mcpServers": {"other": {"command": "x"}, "keel": {"command": "custom", "args": []}}}
    )
    merged = json.loads(apply_mcp_server(existing))
    assert merged["mcpServers"]["other"] == {"command": "x"}
    assert (
        merged["mcpServers"]["keel"]["command"] == "custom"
    )  # a person's own entry is never replaced
    assert apply_mcp_server(apply_mcp_server("")) == apply_mcp_server("")


def test_a_mcp_file_we_do_not_understand_is_not_overwritten() -> None:
    from keel.agents import apply_mcp_server

    for bad in ("{ nope", "[]", '{"mcpServers": []}'):
        with pytest.raises(ValueError):
            apply_mcp_server(bad)


def test_init_agent_writes_mcp_json_but_all_does_not(project: Path) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    assert not (project / ".mcp.json").exists()
    assert main(["init-agent", "--write", "mcp"]) == 0
    assert json.loads((project / ".mcp.json").read_text())["mcpServers"]["keel"]["args"] == ["mcp"]


def test_the_hook_text_does_not_depend_on_mcp_being_registered(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["briefing", "--hook"]) == 0
    text = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "not available" in text and "/mcp" in text and "keel list" in text
    assert "by hand" not in text  # nothing tells an agent the folder is off limits
