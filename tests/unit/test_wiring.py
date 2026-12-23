from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel.agents import apply_mcp_server, apply_session_hook
from keel.doctor import diagnose
from keel.store import Workspace
from keel.wiring import wiring_problems


def found(_: str) -> str:
    return "/usr/local/bin/keel"


def missing(_: str) -> None:
    return None


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return tmp_path


def install_hook(project: Path) -> None:
    path = project / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(apply_session_hook(""), encoding="utf-8")


def test_a_project_with_no_agent_setup_has_nothing_to_report(project: Path) -> None:
    assert wiring_problems(project, which=missing, home=project / "nohome") == []


def test_a_hook_without_keel_on_the_path_is_reported_with_the_fix(project: Path) -> None:
    install_hook(project)
    (project / ".mcp.json").write_text(apply_mcp_server(""), encoding="utf-8")
    problems = wiring_problems(project, which=missing, home=project / "nohome")
    assert len(problems) == 1 and "not on the PATH" in problems[0]
    assert "uv tool install" in problems[0]


def test_a_hook_without_the_mcp_server_is_reported(project: Path) -> None:
    install_hook(project)
    problems = wiring_problems(project, which=found, home=project / "nohome")
    assert len(problems) == 1 and "keel init-agent --write mcp" in problems[0]


def test_an_mcp_server_registered_in_the_users_claude_config_counts(project: Path) -> None:
    install_hook(project)
    home = project / "home"
    home.mkdir()
    config = {"projects": {str(project): {"mcpServers": {"keel": {"command": "keel"}}}}}
    (home / ".claude.json").write_text(json.dumps(config), encoding="utf-8")
    assert wiring_problems(project, which=found, home=home) == []
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {"keel": {}}}), encoding="utf-8")
    assert wiring_problems(project, which=found, home=home) == []


def test_unreadable_agent_files_are_ignored_not_fatal(project: Path) -> None:
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text("{ nope", encoding="utf-8")
    (project / ".mcp.json").write_text("[]", encoding="utf-8")
    assert wiring_problems(project, which=found, home=project / "nohome") == []


def test_the_doctor_reports_wiring_as_warnings_and_names_no_machine_paths(tmp_path: Path) -> None:
    project = tmp_path / "p"
    ws = Workspace.init(project / ".keel", "Wiring")
    install_hook(project)
    report = diagnose(ws.root, {}, which=missing, home=tmp_path / "nohome")
    wiring = [f for f in report.findings if f.code == "wiring"]
    assert wiring and all(f.severity == "warning" for f in wiring) and report.ok
    assert all(str(tmp_path) not in f.message for f in wiring)


# -- a project server in .mcp.json is not usable until Claude Code approves it -------------------------------------


def register_in_project(project: Path) -> None:
    (project / ".mcp.json").write_text(apply_mcp_server(""), encoding="utf-8")


def settings(path: Path, document: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def pending(problems: list[str]) -> list[str]:
    return [p for p in problems if "Pending approval" in p]


def test_a_server_in_mcp_json_that_claude_code_has_not_approved_is_reported_with_how_to_approve(
    project: Path,
) -> None:
    register_in_project(project)
    found_problems = pending(wiring_problems(project, which=found, home=project / "nohome"))
    assert len(found_problems) == 1
    message = found_problems[0]
    assert "no Keel tools" in message and "/mcp" in message and "start `claude`" in message
    assert "command line still works" in message


def test_an_approval_in_the_projects_local_settings_or_a_blanket_approval_clears_it(
    project: Path,
) -> None:
    register_in_project(project)
    local = project / ".claude" / "settings.local.json"
    settings(local, {"enabledMcpjsonServers": ["keel"]})
    assert pending(wiring_problems(project, which=found, home=project / "nohome")) == []
    settings(
        local, {"enabledMcpjsonServers": ["other"]}
    )  # another server's approval does not count
    assert len(pending(wiring_problems(project, which=found, home=project / "nohome"))) == 1
    settings(local, {"enableAllProjectMcpServers": True})
    assert pending(wiring_problems(project, which=found, home=project / "nohome")) == []


def test_approval_in_the_users_settings_or_claude_config_counts_too(project: Path) -> None:
    register_in_project(project)
    home = project / "home"
    settings(home / ".claude" / "settings.json", {"enabledMcpjsonServers": ["keel"]})
    assert pending(wiring_problems(project, which=found, home=home)) == []
    (home / ".claude" / "settings.json").unlink()
    entry = {"projects": {str(project): {"enabledMcpjsonServers": ["keel"]}}}
    (home / ".claude.json").write_text(json.dumps(entry), encoding="utf-8")
    assert pending(wiring_problems(project, which=found, home=home)) == []


def test_a_rejection_is_its_own_warning_and_wins_over_an_approval(project: Path) -> None:
    register_in_project(project)
    settings(
        project / ".claude" / "settings.local.json",
        {"enabledMcpjsonServers": ["keel"], "disabledMcpjsonServers": ["keel"]},
    )
    problems = wiring_problems(project, which=found, home=project / "nohome")
    assert (
        len(problems) == 1
        and "reset-project-choices" in problems[0]
        and "Pending approval" not in problems[0]
    )


def test_no_approval_warning_when_the_server_is_registered_for_the_user_or_keel_is_missing(
    project: Path,
) -> None:
    register_in_project(project)
    home = project / "home"
    home.mkdir()
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"keel": {}}}), encoding="utf-8"
    )  # `claude mcp add`: no approval step
    assert pending(wiring_problems(project, which=found, home=home)) == []
    assert (
        pending(wiring_problems(project, which=missing, home=project / "nohome")) == []
    )  # the PATH problem is the one to fix first


def test_claude_config_dir_is_where_the_users_claude_files_are_read(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_in_project(project)
    config = project / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    settings(config / "settings.json", {"enabledMcpjsonServers": ["keel"]})
    assert pending(wiring_problems(project, which=found)) == []
    (config / "settings.json").unlink()
    entry: dict[str, object] = {"projects": {str(project): {"enabledMcpjsonServers": ["keel"]}}}
    settings(config / ".claude.json", entry)
    assert pending(wiring_problems(project, which=found)) == []


def test_a_file_that_is_not_claudes_shape_is_ignored(project: Path) -> None:
    register_in_project(project)
    local = project / ".claude" / "settings.local.json"
    local.parent.mkdir(parents=True)
    local.write_text("[1, 2, 3]", encoding="utf-8")
    assert len(pending(wiring_problems(project, which=found, home=project / "nohome"))) == 1
