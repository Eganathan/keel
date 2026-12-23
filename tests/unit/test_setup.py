from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel.agents import agents_md_block, apply_block
from keel.briefing_text import render
from keel.cli import main
from keel.errors import ValidationError
from keel.presets import install_tracker
from keel.setup import MODE_TEXT, STEPS, setup_status
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


@pytest.fixture
def hub(tmp_path: Path) -> Workspace:
    for name in ("android", "ios", "docs"):
        (tmp_path / "projects" / name).mkdir(parents=True)
    ws = Workspace.init(tmp_path / ".keel", "Hub")
    install_tracker(ws)
    ws.set_projects("projects", ignore=["docs"])
    return ws


def steps(ws: Workspace) -> dict[str, dict[str, object]]:
    return {s["id"]: s for s in setup_status(ws)["steps"]}


def test_a_fresh_hub_lists_what_is_left(hub: Workspace) -> None:
    status = setup_status(hub)
    found = steps(hub)
    assert [s["id"] for s in status["steps"]] == [
        "workspace",
        "projects",
        "home",
        "agent-files",
        "hook",
        "mcp",
        "modes",
        "docs",
        "telegram",
        "permissions",
        "health",
    ]  # fmt: skip
    assert found["workspace"]["state"] == "done"
    assert found["home"]["state"] == "done"  # not inside a git repository: nothing to decide
    assert found["projects"]["state"] == "decide" and found["projects"]["default"] == "all"
    assert "android" in str(found["projects"]["question"]) and "docs" not in str(
        found["projects"]["question"]
    )
    assert found["agent-files"]["action"] == {"command": "keel init-agent --write all"}
    assert found["mcp"]["state"] == "pending" and found["hook"]["state"] == "pending"
    assert "need attention" in status["summary"] and status["mode"] == "ask"
    assert status["instructions"] == MODE_TEXT["ask"]


def test_steps_turn_done_as_they_are_dealt_with(hub: Workspace) -> None:
    box = Toolbox(hub, client="cli")
    result = box.call("apply_setup", {"step": "projects", "ids": ["android"], "ignore": ["ios"]})
    assert result == {"step": "projects", "tracked": ["android"], "ignored": ["ios"]}
    assert steps(hub)["projects"]["state"] == "done"  # tracked, or ignored for good: no nagging
    assert "ios" in hub.projects_ignore


def test_the_mode_is_stored_and_changes_the_instructions(hub: Workspace) -> None:
    box = Toolbox(hub, client="cli")
    assert box.call("apply_setup", {"step": "mode", "choice": "auto"})["mode"] == "auto"
    assert (
        Workspace.open(hub.root).agent_setup == "auto"
    )  # stored in the workspace, so later sessions follow it
    assert setup_status(hub)["instructions"] == MODE_TEXT["auto"]
    hub.set_agent_setup("ask")
    assert hub.agent_setup == "ask"
    with pytest.raises(ValidationError):
        hub.set_agent_setup("sure")


def test_apply_setup_refuses_empty_or_unknown_requests(hub: Workspace) -> None:
    box = Toolbox(hub, client="cli")
    for bad in (
        {"step": "projects"},
        {"step": "mode"},
        {"step": "projects", "ids": ["nope"]},
        {"step": "other"},
    ):
        with pytest.raises(ToolError):
            box.call("apply_setup", bad)
    assert hub.list_items("projects") == []  # nothing was changed
    assert "apply_setup" not in {t.name for t in Toolbox(hub, read_only=True).tools()}
    assert "setup_status" in {t.name for t in Toolbox(hub, read_only=True).tools()}


def test_agent_files_step_follows_the_files(hub: Workspace) -> None:
    project = hub.root.parent
    assert main(["init-agent", "--write", "all", "--workspace", str(hub.root)]) == 0
    assert steps(hub)["agent-files"]["state"] == "done"
    block = project / "AGENTS.md"
    block.write_text(
        apply_block("", agents_md_block()).replace("Keel", "Kiel", 1)
    )  # edited by hand
    assert steps(hub)["agent-files"]["state"] == "done"  # an edit is a choice, not a fault


def approve(project: Path, key: str = "enabledMcpjsonServers") -> None:
    path = project / ".claude" / "settings.local.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({key: ["keel"]}), encoding="utf-8")


def test_the_mcp_step_shows_whether_claude_code_has_approved_the_server(hub: Workspace) -> None:
    assert main(["init-agent", "--write", "mcp", "--workspace", str(hub.root)]) == 0
    step = steps(hub)["mcp"]
    assert step["state"] == "pending" and "not approved" in str(step["detail"])
    assert "/mcp" in str(step["detail"]) and "action" not in step  # only a person can approve
    approve(hub.root.parent)
    step = steps(hub)["mcp"]
    assert step["state"] == "done" and "approved" in str(step["detail"])
    approve(hub.root.parent, "disabledMcpjsonServers")
    step = steps(hub)["mcp"]
    assert step["state"] == "pending" and "reset-project-choices" in str(step["detail"])


def test_a_server_added_with_claude_mcp_add_needs_no_approval(
    hub: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["init-agent", "--write", "mcp", "--workspace", str(hub.root)]) == 0
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {"keel": {}}}))
    step = steps(hub)["mcp"]
    assert step["state"] == "done" and step["detail"] == "In place."


def test_the_briefing_carries_one_cheap_line_until_setup_is_done(hub: Workspace) -> None:
    box = Toolbox(hub, client="cli")
    data = box.call("briefing", {"all_projects": True})
    assert "setup_status" in data["setup"]["next"] and data["setup"]["mode"] == "ask"
    text = "\n".join(render(data))
    assert "Setup" in text and "need attention" in text


def test_optional_chores_stay_out_of_the_briefing_once_the_essentials_are_done(
    hub: Workspace,
) -> None:
    for what in ("all", "hooks", "mcp"):
        assert main(["init-agent", "--write", what, "--workspace", str(hub.root)]) == 0
    approve(hub.root.parent)
    found = steps(hub)
    assert (
        found["modes"]["state"] != "done" or found["permissions"]["state"] != "done"
    )  # chores remain
    data = Toolbox(hub, client="hook").call("briefing", {"all_projects": True})
    assert "setup" not in data  # ... but `keel setup` lists them; a coding session is not nagged


def test_setup_command_shows_the_checklist_and_sets_the_mode(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["setup", "--workspace", str(hub.root)]) == 0
    out = capsys.readouterr().out
    assert "[decide] Projects to track" in out and "run: keel init-agent --write hooks" in out
    assert main(["setup", "--workspace", str(hub.root), "--mode", "auto"]) == 0
    assert "mode auto" in capsys.readouterr().out
    assert Workspace.open(hub.root).agent_setup == "auto"


def test_every_step_is_data_a_new_feature_adds_one_function() -> None:
    assert len(STEPS) == 11 and all(callable(s) for s in STEPS)


def test_setup_and_the_mcp_registration_work_before_a_workspace_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "projects" / "app").mkdir(parents=True)
    (tmp_path / "projects" / "app" / "package.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KEEL_WORKSPACE", raising=False)
    assert main(["setup"]) == 0
    out = capsys.readouterr().out
    assert "no Keel workspace" in out and "projects/app" in out and "init_workspace" in out
    assert main(["init-agent", "--write", "mcp"]) == 0
    assert '"mcp"' in (tmp_path / ".mcp.json").read_text() and not (tmp_path / ".keel").exists()
    assert main(["setup", "--mode", "auto"]) == 1  # a mode needs a workspace


def test_the_modes_step_is_a_decision_until_modes_are_generated_or_declined(hub: Workspace) -> None:
    assert steps(hub)["modes"]["state"] == "decide"
    assert steps(hub)["modes"]["default"] == "generate"
    assert main(["modes", "sync", "--write", "--workspace", str(hub.root)]) == 0
    assert steps(hub)["modes"]["state"] == "done"


def test_declining_modes_settles_the_step_and_writes_no_command(hub: Workspace) -> None:
    assert main(["modes", "none", "--workspace", str(hub.root)]) == 0
    assert steps(hub)["modes"]["state"] == "done"
    assert not (hub.root.parent / ".claude" / "commands").exists()
