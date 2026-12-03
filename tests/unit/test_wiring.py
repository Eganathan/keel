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
